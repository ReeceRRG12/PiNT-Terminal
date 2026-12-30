"""Live session moves with synthetic transports and real encrypted recordings."""

import gc
import os
from pathlib import Path
from types import SimpleNamespace
import weakref

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QSettings, Qt, Signal
from PySide6.QtGui import QInputMethodEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QPushButton

from pint_terminal.app import MainWindow
from pint_terminal.models import Host
from pint_terminal.recordings import RecordingError
from pint_terminal.transfer_queue import Transfer
from pint_terminal.vault import Workspace


class ControlledWorker(QObject):
    output = Signal(str)
    status = Signal(str)
    error = Signal(str)
    host_key = Signal(str, str)
    changed_host_key = Signal(object)
    ended = Signal()

    def __init__(self, host, known_hosts, parent):
        super().__init__(parent)
        self.host = host
        self.running = False
        self.calls = []
        self.sent = []

    def start(self):
        self.calls.append("start")
        self.running = True
        self.status.emit("Connected")

    def send(self, data):
        self.sent.append(data)

    def resize(self, columns, rows):
        self.columns, self.rows = columns, rows

    def isRunning(self):
        return self.running

    def reconnect(self):
        self.calls.append("reconnect")
        if not self.running:
            self.start()

    def disconnect(self):
        self.calls.append("disconnect")
        self.running = False

    def wait(self, timeout):
        return not self.running


@pytest.fixture
def lab(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr("pint_terminal.app.SessionWorker", ControlledWorker)
    monkeypatch.setattr(QApplication, "clipboard", lambda: SimpleNamespace(text=lambda: "paste"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text, *_: pytest.fail(f"{title}: {text}"))
    workspace = Workspace.create(tmp_path / "lab.pint", "synthetic workspace")
    name = "Link & uplink " * 12
    workspace.hosts = [
        Host(name=name, address="192.0.2.1"),
        Host(name=name, address="192.0.2.2", protocol="telnet"),
        Host(name=name, address="COM3", protocol="serial"),
    ]
    workspace.save()
    window = MainWindow(workspace, settings=QSettings(str(tmp_path / "lab.ini"), QSettings.IniFormat))
    window.resize(1100, 720)
    window.show()
    window.activateWindow()
    app.processEvents()
    yield app, window
    if not window.store._closed:
        window.close()
    window.deleteLater()
    app.processEvents()


def draw(pane):
    for _ in range(100):
        pane.drain_output()
        if pane._output_queue.empty() and not pane._undrawn:
            return
    pytest.fail("Output did not drain")


def focus(app, pane):
    pane.window().activateWindow()
    pane.terminal.setFocus()
    app.processEvents()
    assert app.focusWidget() is pane.terminal


def find(app, pane, query):
    focus(app, pane)
    QTest.keyClick(pane.terminal, Qt.Key_F, Qt.ControlModifier)
    assert pane.find_input.hasFocus()
    QTest.keyClicks(pane.find_input, query)
    for _ in range(100):
        app.processEvents()
        if not pane.terminal._find_timer.isActive():
            break
    assert pane.terminal.selected_text() == query


def numbered(end, first, stop):
    return "".join(f"{end}-{index:04d}\r\n" for index in range(first, stop))


def test_split_pop_resize_dock_preserves_input_history_and_recordings(lab):
    app, window = lab
    area = window.session_area
    for host in window.workspace.hosts[:2]:
        window.open_terminal(host)
    a, b = window.sessions
    originals = [(p, p.worker, p.terminal, p.session_id) for p in (a, b)]
    assert window.session_tabs.count() == 2
    area.move_other(b)
    app.processEvents()
    assert area.tabs_for(a) is not area.tabs_for(b)
    assert a.isVisible() and b.isVisible()
    for pane, end in ((a, "A"), (b, "B")):
        pane.worker.output.emit(numbered(end, 0, 64))
        draw(pane)
        assert pane.terminal.history_count > 7
        focus(app, pane)
        QTest.keyClicks(pane.terminal, end.lower())
    QTest.keyClick(b.terminal, Qt.Key_V, Qt.ControlModifier | Qt.ShiftModifier)
    # A delayed UI event addressed to a previously focused terminal must go nowhere.
    a.terminal.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_X, Qt.NoModifier, "x"))
    a.terminal.paste()
    composition = QInputMethodEvent()
    composition.setCommitString("stale")
    a.terminal.inputMethodEvent(composition)
    find(app, a, "A-0006")
    find(app, b, "B-0007")
    b.terminal.paste()  # Focus is in Find.
    assert a.worker.sent == ["a"] and b.worker.sent == ["b", "paste"]

    # Queue another chunk immediately before each move, before Qt can draw it.
    for pane, end in ((a, "A"), (b, "B")):
        pane.worker.output.emit(numbered(end, 64, 88))
        assert not pane._output_queue.empty()
    popup = area.pop_out(b)
    app.processEvents()
    assert b.window() is popup and b.isVisible() and area.tabs_for(b) is None
    initial = b.worker.columns, b.worker.rows
    popup.resize(popup.width() + 180, popup.height() + 90)
    app.processEvents()
    assert (b.worker.columns, b.worker.rows) != initial
    assert (b.worker.columns, b.worker.rows) == (b.terminal.screen.columns, b.terminal.screen.lines)
    for pane, end in ((a, "A"), (b, "B")):
        pane.worker.output.emit(numbered(end, 88, 112))
        draw(pane)
        pane.worker.output.emit(numbered(end, 112, 136))
    area.dock(b)
    app.processEvents()
    assert b.window() is window and area.tabs_for(b).currentWidget() is b
    assert window.sessions == [a, b]
    for pane, worker, terminal, session_id in originals:
        assert pane.worker is worker and pane.terminal is terminal and pane.session_id == session_id
        assert worker.calls == ["start"]
        assert (worker.columns, worker.rows) == (terminal.screen.columns, terminal.screen.lines)
    assert a.terminal.selected_text() == a.find_input.text() == "A-0006"
    assert b.terminal.selected_text() == b.find_input.text() == "B-0007"
    for pane, end in ((a, "A"), (b, "B")):
        pane.worker.output.emit(numbered(end, 136, 160))
        draw(pane)
        # Docking into the surviving group may have put both sessions in one strip.
        area.tabs_for(pane).setCurrentWidget(pane)
        app.processEvents()
        find(app, pane, f"{end}-0099")
        pane.terminal.select_all()
        assert pane.terminal.selected_text().splitlines() == numbered(end, 0, 160).splitlines()
    assert a.worker.sent == ["a"] and b.worker.sent == ["b", "paste"]

    workspace = window.workspace
    assert window.close()
    assert b"B-0099" not in workspace.recordings_path.read_bytes()
    with Workspace.open(workspace.path, "synthetic workspace").open_recordings() as store:
        sessions = store.list_sessions()
        assert {s["id"] for s in sessions} == {entry[3] for entry in originals}
        assert all(s["ended"] for s in sessions)
        for end, (_, _, _, session_id) in zip("AB", originals):
            assert "".join(store.read_output(session_id)) == numbered(end, 0, 160)


def test_serial_reconnect_while_detached_never_replays_input(lab):
    app, window = lab
    window.open_terminal(window.workspace.hosts[2])
    pane, = window.sessions
    worker, session_id = pane.worker, pane.session_id
    focus(app, pane)
    QTest.keyClicks(pane.terminal, "a")
    worker.output.emit("before\r\n")
    popup = window.session_area.pop_out(pane)
    focus(app, pane)
    QTest.keyClicks(pane.terminal, "b")
    worker.status.emit("Disconnected")
    QTest.keyClicks(pane.terminal, "x")
    pane.reconnect_button.click()
    assert worker.calls == ["start", "reconnect"]
    worker.status.emit("Connected")
    worker.output.emit("after\r\n")
    draw(pane)
    focus(app, pane)
    QTest.keyClicks(pane.terminal, "c")
    popup.close()
    app.processEvents()
    assert pane.window() is window and pane.worker is worker
    assert worker.calls == ["start", "reconnect"] and worker.sent == ["a", "b", "c"]
    assert pane.session_id == session_id
    assert window.store.read_output(session_id) == ["before\r\n", "after\r\n"]
    pane.terminal.select_all()
    assert pane.terminal.selected_text() == "before\nafter"


def test_independent_tabs_change_sides_and_return_to_their_group(lab):
    app, window = lab
    area = window.session_area
    for host in window.workspace.hosts:
        window.open_terminal(host)
    a, b, c = window.sessions
    modifiers = Qt.ControlModifier | Qt.ShiftModifier
    focus(app, c)
    QTest.keyClick(c.terminal, Qt.Key_M, modifiers)
    app.processEvents()
    QTest.keyClick(c.terminal, Qt.Key_J, modifiers)
    app.processEvents()
    assert b.terminal.hasFocus()
    QTest.keyClick(b.terminal, Qt.Key_M, modifiers)
    app.processEvents()
    assert area.tabs_for(c) is area.tabs_for(b)
    assert area.tabs_for(a).currentWidget() is a
    assert area.tabs_for(b).currentWidget() is b
    assert a.mapTo(window, QPoint()).x() < b.mapTo(window, QPoint()).x()
    # The tabs have identical, long device names. Their identities must remain distinct.
    assert area.tabs_for(c).tabText(0) != area.tabs_for(c).tabText(1)
    QTest.keyClick(b.terminal, Qt.Key_S, modifiers)
    app.processEvents()
    assert b.mapTo(window, QPoint()).x() < a.mapTo(window, QPoint()).x()
    QTest.keyClick(b.terminal, Qt.Key_O, modifiers)
    app.processEvents()
    assert area.tabs_for(c).currentWidget() is c
    assert area.tabs_for(b) is None
    focus(app, b)
    QTest.keyClicks(b.terminal, "b")
    c.terminal.paste()
    QTest.keyClick(b.terminal, Qt.Key_O, modifiers)
    app.processEvents()
    assert area.tabs_for(c) is area.tabs_for(b)
    assert area.tabs_for(a).currentWidget() is a
    assert [p.worker.sent for p in (a, b, c)] == [[], ["b"], []]
    assert all(p.worker.calls == ["start"] for p in (a, b, c))


def test_find_keeps_keyboard_focus_through_split_pop_and_dock(lab):
    app, window = lab
    for host in window.workspace.hosts[:2]:
        window.open_terminal(host)
    a, b = window.sessions
    focus(app, b)
    QTest.keyClick(b.terminal, Qt.Key_F, Qt.ControlModifier)
    modifiers = Qt.ControlModifier | Qt.ShiftModifier
    QTest.keyClicks(b.find_input, "s")
    QTest.keyClick(b.find_input, Qt.Key_M, modifiers)
    app.processEvents()
    assert window.session_area.split() and b.find_input.hasFocus()
    QTest.keyClicks(app.focusWidget(), "w")
    QTest.keyClick(b.find_input, Qt.Key_O, modifiers)
    app.processEvents()
    assert b.window() is not window and b.find_input.hasFocus()
    QTest.keyClicks(app.focusWidget(), "i")
    QTest.mouseClick(b.pop_button, Qt.LeftButton)
    app.processEvents()
    assert b.window() is window and b.find_input.hasFocus()
    QTest.keyClicks(app.focusWidget(), "tch")
    assert b.find_input.text() == "switch"
    assert not a.worker.sent and not b.worker.sent


def test_unavailable_split_shortcuts_cannot_send_control_characters(lab, monkeypatch):
    app, window = lab
    window.open_terminal(window.workspace.hosts[0])
    pane, = window.sessions
    # Simulate Windows terminal key translation, where Ctrl+M sends Return.
    monkeypatch.setattr("pint_terminal.terminal.sys", SimpleNamespace(platform="win32"))
    for _ in range(2):
        focus(app, pane)
        for key in (Qt.Key_M, Qt.Key_J, Qt.Key_S, Qt.Key_Left, Qt.Key_Right):
            QTest.keyClick(pane.terminal, key, Qt.ControlModifier | Qt.ShiftModifier)
        assert not window.session_area.split() and not pane.worker.sent
        pane.pop_button.click()
        app.processEvents()


@pytest.fixture
def windows(lab):
    app, window = lab
    for host in window.workspace.hosts:
        window.open_terminal(host)
    a, b, c = window.sessions
    owners = [window, window.session_area.pop_out(b), window.session_area.pop_out(c)]
    app.processEvents()
    for pane in (a, b, c):
        pane.worker.output.emit("private output\r\n")
        draw(pane)
        assert pane.terminal.isVisible()
    return app, window, (a, b, c), owners


def check_usable(app, window, panes, owners):
    assert not window.closing_workspace and not window.store._closed
    for pane, owner in zip(panes, owners):
        assert pane.window() is owner and pane.terminal.isVisible()
        focus(app, pane)
        QTest.keyClicks(pane.terminal, "k")
        assert pane.worker.sent == ["k"]


def check_locked(window, panes, owners):
    # No event-loop turn or deferred destruction should be needed to hide output.
    assert window.store._closed and not window.session_area.detached
    assert all(not owner.isVisible() for owner in owners)
    assert all(not pane.worker.isRunning() and not pane.terminal.isVisible() for pane in panes)


def test_lock_blocked_by_transfer_then_cancelled_then_approved(windows, monkeypatch, tmp_path):
    app, window, panes, owners = windows
    lock = next(b for b in window.sidebar.findChildren(QPushButton) if b.text() == "Lock && close")
    prompts = []
    transfer = Transfer(panes[0].host, "/", tmp_path / "file", "file", upload=True, state="Sending")
    with monkeypatch.context() as patch:
        patch.setattr(window.file_queue, "active", transfer)
        patch.setattr(QMessageBox, "information", lambda parent, title, *_: prompts.append(title))
        lock.click()
        assert prompts == ["Transfer in progress"] and window.file_queue.active is transfer
        assert all(owner.isVisible() for owner in owners)
    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda parent, title, *_: prompts.append(title) or QMessageBox.No)
        lock.click()
        assert prompts[-1] == "Close workspace"
        assert all(p.worker.calls == ["start"] for p in panes)
        check_usable(app, window, panes, owners)
    lock.click()
    check_locked(window, panes, owners)


def test_cancel_unsaved_workspace_keeps_every_window_then_close_anyway(windows, monkeypatch):
    app, window, panes, owners = windows
    original = window.workspace.path.read_bytes()
    window.workspace.hosts[0].name = "unsaved change"

    def fail():
        raise OSError("Synthetic save failure")

    def respond(prompt):
        assert prompt.text() == "Synthetic save failure"
        if cancel:
            prompt.escapeButton().click()
        else:
            next(b for b in prompt.buttons() if b.text().replace("&", "") == "Close anyway").click()

    with monkeypatch.context() as patch:
        patch.setattr(window.workspace, "save", fail)
        patch.setattr(QMessageBox, "exec", respond)
        cancel = True
        assert not window.close()
        check_usable(app, window, panes, owners)
        cancel = False
        assert window.close()
    check_locked(window, panes, owners)
    assert window.workspace.path.read_bytes() == original


def test_explicit_close_session_confirms_before_removing_a_popout(windows, monkeypatch):
    app, window, (a, b, c), owners = windows
    decisions = iter([QMessageBox.No, QMessageBox.Yes])

    def answer(parent, title, text, *_):
        assert parent is owners[1] and title == "Close session" and b.host.address in text
        return next(decisions)

    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "question", answer)
        b.close_button.click()
        check_usable(app, window, (a, b, c), owners)
        b.close_button.click()
    assert not owners[1].isVisible() and not b.isVisible()
    assert not b.worker.isRunning() and b not in window.session_area.detached
    assert window.sessions == [a, c] and all(p.worker.isRunning() for p in (a, c))


def test_recording_failure_stops_only_its_session_and_cancelled_finish_allows_recovery(windows, monkeypatch):
    app, window, panes, owners = windows
    a, b, c = panes
    original_finish = window.store.finish_session

    def fail_append(*_):
        raise RecordingError("Synthetic write failure")

    def fail_finish(session_id, status):
        if session_id == b.session_id:
            raise RecordingError("Synthetic finish failure")
        original_finish(session_id, status)

    with monkeypatch.context() as patch:
        patch.setattr(window.store, "append_output", fail_append)
        b.worker.output.emit("unsaved output")
    assert "Recording failed" in b.state.text() and not b.worker.isRunning()
    assert a.worker.isRunning() and c.worker.isRunning()
    assert window.store.read_output(b.session_id) == ["private output\r\n"]
    prompts = []

    def answer(parent, title, *_):
        prompts.append(title)
        return QMessageBox.No if title == "Recording not finished" and cancel else QMessageBox.Yes

    with monkeypatch.context() as patch:
        patch.setattr(window.store, "finish_session", fail_finish)
        patch.setattr(QMessageBox, "question", answer)
        cancel = True
        assert not window.close()
        assert prompts == ["Close workspace", "Recording not finished"]
        # The late failure comes after approving disconnect. Recovery is manual.
        for pane in panes:
            if not pane.worker.isRunning():
                pane.reconnect_button.click()
            pane.worker.output.emit("recovered\r\n")
            draw(pane)
            assert window.store.read_output(pane.session_id)[-1] == "recovered\r\n"
        check_usable(app, window, panes, owners)
        cancel = False
        assert window.close()
        assert prompts.count("Recording not finished") == 2
    check_locked(window, panes, owners)


def test_tab_clicks_and_keyboard_select_the_input_target(lab):
    app, window = lab
    area = window.session_area
    for host in window.workspace.hosts:
        window.open_terminal(host)
    a, b, c = window.sessions
    area.move_other(b)
    focus(app, b)
    # Even clicking a tab which was already visible must take focus from the other column.
    for pane, letter in ((c, "c"), (b, "b"), (a, "a")):
        tabs = area.tabs_for(pane)
        bar = tabs.tabBar()
        QTest.mouseClick(bar, Qt.LeftButton, Qt.NoModifier, bar.tabRect(tabs.indexOf(pane)).center())
        app.processEvents()
        assert pane.terminal.hasFocus() and pane.badge.text().endswith(" INPUT")
        QTest.keyClicks(app.focusWidget(), letter)
    QTest.keyClick(a.terminal, Qt.Key_PageDown, Qt.ControlModifier)
    assert c.terminal.hasFocus()
    QTest.keyClick(c.terminal, Qt.Key_PageUp, Qt.ControlModifier)
    assert a.terminal.hasFocus()
    assert [p.worker.sent for p in window.sessions] == [["a"], ["b"], ["c"]]
    a.disconnect()
    a.worker.status.emit("Connected")  # Already queued by the old transport.
    assert "INPUT" not in a.badge.text() and not a.terminal.connected
    QTest.keyClicks(a.terminal, "x")
    assert a.worker.sent == ["a"]


def test_dock_all_undoes_tab_removals_in_order(lab):
    app, window = lab
    area = window.session_area
    for host in window.workspace.hosts:
        window.open_terminal(host)
    a, b, c = window.sessions
    area.pop_out(b)
    area.pop_out(c)
    area.window_choices()
    area.windows_menu.actions()[-1].trigger()
    app.processEvents()
    assert not area.detached
    assert [area.first.widget(i) for i in range(3)] == [a, b, c]


def test_windows_menu_does_not_keep_closed_sessions(lab):
    app, window = lab
    area = window.session_area

    def settle():
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        gc.collect()

    for host in window.workspace.hosts:
        window.open_terminal(host)
        area.pop_out(window.sessions[-1])
    for _ in range(4):
        area.window_choices()
    settle()
    entries = area.windows_menu.findChildren(QMenu)
    assert len(entries) == 3
    entries[0].actions()[1].trigger()  # Dock back, from the menu itself.
    assert len(area.detached) == 2
    closed = [weakref.ref(pane) for pane in area.detached]
    for pane in list(area.detached):
        window.close_pane(pane)
    del pane, entries
    settle()
    assert [reference() for reference in closed] == [None, None]
