"""Offline regressions for reconnects and output awaiting a view change."""

import asyncio
import threading
from types import SimpleNamespace

import pytest

from test_session_moves import draw, focus, lab

from PySide6.QtWidgets import QApplication

from pint_terminal.transport import SessionWorker


def test_second_reconnect_before_finished_dispatch_leaves_no_orphan(lab, monkeypatch):
    app, window = lab
    started, stopping, release, restarted = (threading.Event() for _ in range(4))

    async def synthetic_session(worker):
        first = not started.is_set()
        worker.status.emit("Connected")
        (started if first else restarted).set()
        try:
            await asyncio.sleep(10)
        finally:
            if first:
                stopping.set()
                release.wait(5)

    # Exercise real thread cancellation and Qt's queued finished signal, without a socket.
    monkeypatch.setattr(SessionWorker, "_session", synthetic_session)
    monkeypatch.setattr("pint_terminal.app.SessionWorker", SessionWorker)
    window.open_terminal(window.workspace.hosts[0])
    pane, = window.sessions
    original = pane.worker
    try:
        assert started.wait(3)
        pane.disconnect()
        assert stopping.wait(3)
        pane.reconnect()
        release.set()
        assert original.wait(3000)  # Do not dispatch Qt's finished signal yet.
        pane.reconnect()
        app.processEvents()
        assert restarted.wait(3)
        app.processEvents()
        assert pane.worker.isRunning()
        assert [w for w in pane.findChildren(SessionWorker) if w.isRunning()] == [pane.worker]
        pane.disconnect()
        assert pane.worker.wait(3000)
        app.processEvents()
        assert not any(w.isRunning() for w in pane.findChildren(SessionWorker))
    finally:
        # Stop even a second, unowned thread if the original race returns.
        release.set()
        workers = pane.findChildren(SessionWorker)
        for worker in workers:
            worker.disconnect()
        for worker in workers:
            assert worker.wait(3000)
        app.processEvents()


def reconnect(pane, manual):
    if manual:
        pane.disconnect()
        pane.reconnect()
    else:
        pane.worker.status.emit("Reconnecting in 1s")
        pane.worker.status.emit("Connecting")
        pane.worker.status.emit("Connected")


@pytest.mark.parametrize("manual", [True, False], ids=["manual", "automatic"])
def test_paste_cannot_outlive_the_connection_that_requested_it(lab, monkeypatch, manual):
    app, window = lab
    window.open_terminal(window.workspace.hosts[0])
    pane, = window.sessions
    window.session_area.pop_out(pane)
    focus(app, pane)
    draw(pane)
    original = pane.worker

    def read_clipboard():
        # The platform clipboard can dispatch events while waiting for its owner.
        reconnect(pane, manual)
        draw(pane)
        assert pane.terminal.accepts_input() and pane.terminal.connected
        return "old clipboard"

    monkeypatch.setattr(QApplication, "clipboard", lambda: SimpleNamespace(text=read_clipboard))
    pane.terminal.paste()
    assert not original.sent and not pane.worker.sent
    monkeypatch.setattr(QApplication, "clipboard", lambda: SimpleNamespace(text=lambda: "fresh"))
    pane.terminal.paste()
    assert pane.worker.sent == ["fresh"]


@pytest.mark.parametrize("manual", [True, False], ids=["manual", "automatic"])
def test_pending_status_query_only_replies_on_its_original_connection(lab, manual):
    _, window = lab
    window.open_terminal(window.workspace.hosts[1])
    pane, = window.sessions
    draw(pane)
    original = pane.worker
    before = "old output\r\n\x1b[5n"
    original.output.emit(before)
    reconnect(pane, manual)
    draw(pane)
    assert not pane.worker.sent
    after = "new output\x1b[5n"
    pane.worker.output.emit(after)
    draw(pane)
    assert pane.worker.sent == ["\x1b[0n"]
    pane.terminal.select_all()
    assert pane.terminal.selected_text() == "old output\nnew output"
    assert window.store.read_output(pane.session_id) == [before, after]


def test_split_cannot_rewrap_a_pending_progress_redraw(lab):
    app, window = lab
    for host in window.workspace.hosts[:2]:
        window.open_terminal(host)
    pane = window.sessions[-1]
    app.processEvents()
    draw(pane)
    pane.output_timer.stop()
    columns = pane.terminal.screen.columns
    # The device erased one wide progress row before it learnt of the split.
    progress = "begin\r\n" + "x" * (columns - 1) + "\r\x1b[2Kdone\r\n"
    pane.worker.output.emit(progress)
    window.session_area.move_other(pane)
    app.processEvents()
    assert pane.worker.columns < columns - 1
    pane.worker.output.emit("next")
    draw(pane)
    pane.terminal.select_all()
    assert pane.terminal.selected_text() == "begin\ndone\nnext"
    assert window.store.read_output(pane.session_id) == [progress, "next"]
