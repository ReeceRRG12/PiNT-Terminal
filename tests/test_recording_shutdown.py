"""Recording faults during shutdown, using the isolated session lab."""

import threading

import pytest
from test_session_moves import draw, lab

from PySide6.QtWidgets import QFileDialog, QMessageBox

from pint_terminal.recordings import RecordingError
from pint_terminal.vault import Workspace


@pytest.mark.parametrize("whole_workspace", [False, True], ids=["popout", "lock"])
def test_undelivered_output_failure_survives_close_and_cancel(lab, monkeypatch, whole_workspace):
    app, window = lab
    window.open_terminal(window.workspace.hosts[0])
    pane, = window.sessions
    popup = window.session_area.pop_out(pane)
    app.processEvents()
    pane.worker.output.emit("saved before the fault\r\n")
    prompts = []

    def fail_append(*args):
        raise RecordingError("Synthetic write failure")

    def cancel(parent, title, text, buttons, default):
        prompts.append((parent, title, text, default))
        return QMessageBox.No

    with monkeypatch.context() as patch:
        patch.setattr(window.store, "append_output", fail_append)
        patch.setattr(QMessageBox, "question", cancel)
        # The transport stops before the GUI gets to deliver its error notification.
        writer = threading.Thread(target=pane.worker.output.emit, args=("missing output",))
        writer.start()
        writer.join(timeout=3)
        assert not writer.is_alive() and not pane.worker.isRunning()
        assert pane.recording_error is None
        if whole_workspace:
            assert not window.close()
        else:
            window.close_pane(pane)

    (parent, title, text, default), = prompts
    assert parent is (window if whole_workspace else popup)
    assert title == "Recording not finished" and default == QMessageBox.No
    assert pane.host.address in text and "Synthetic write failure" in text
    assert "missing output" not in text
    assert window.isVisible() and popup.isVisible() and not window.closing_workspace
    assert window.session_area.detached[pane] is popup
    record, = window.store.list_sessions()
    assert record["ended"] and record["status"] == "Recording failed: Synthetic write failure"
    assert window.store.read_output(pane.session_id) == ["saved before the fault\r\n"]

    # The original queued notification must not stop a later connection.
    pane.reconnect()
    app.processEvents()
    assert pane.worker.isRunning() and pane.terminal.connected
    pane.worker.output.emit("after reconnect\r\n")
    draw(pane)
    assert window.store.read_output(pane.session_id) == ["saved before the fault\r\n", "after reconnect\r\n"]
    assert window.close() and not popup.isVisible()


@pytest.mark.parametrize("choice", ["Save a copy…", "Close anyway"])
def test_workspace_save_choice_does_not_accept_recording_failures(lab, monkeypatch, tmp_path, choice):
    app, window = lab
    for host in window.workspace.hosts[:2]:
        window.open_terminal(host)
    first, second = window.sessions
    popup = window.session_area.pop_out(second)
    app.processEvents()
    copy = tmp_path / "copy.pint"
    prompts = []

    def fail_save():
        raise OSError("Workspace unavailable")

    def choose(prompt):
        next(b for b in prompt.buttons() if b.text().replace("&", "") == choice).click()

    def fail_finish(session_id, status):
        raise RecordingError("Synthetic finish failure")

    def answer(parent, title, text, *args):
        if title == "Recording not finished":
            prompts.append(text)
            if len(prompts) == 2:
                return QMessageBox.No
        return QMessageBox.Yes

    with monkeypatch.context() as patch:
        patch.setattr(window.workspace, "save", fail_save)
        patch.setattr(QMessageBox, "exec", choose)
        patch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(copy), ""))
        patch.setattr(window.store, "finish_session", fail_finish)
        patch.setattr(QMessageBox, "question", answer)
        assert not window.close()

    assert len(prompts) == 2
    assert first.host.address in prompts[0] and second.host.address in prompts[1]
    assert all("Synthetic finish failure" in text for text in prompts)
    if choice == "Save a copy…":
        assert Workspace.open(copy, "synthetic workspace").hosts == window.workspace.hosts
    else:
        assert not copy.exists()
    assert window.isVisible() and popup.isVisible() and not window.store._closed
    assert not window.closing_workspace and window.sessions == [first, second]
    assert window.close() and not popup.isVisible()
