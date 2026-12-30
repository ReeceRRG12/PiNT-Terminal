"""Exercise separate terminal windows with synthetic workspaces and no transports."""

import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from pint_terminal.app import MainWindow, SessionWorker
from pint_terminal.appearance import PASTE_KEY, SettingsDialog
from pint_terminal.models import Host
from pint_terminal.session_layout import Placeholder
from pint_terminal.transport import ChangedHostKey
from pint_terminal.vault import Workspace


@pytest.fixture
def lab(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(SessionWorker, "start", lambda worker: worker.status.emit("Connected"))
    settings = QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat)
    ws = Workspace.create(tmp_path / "windows.pint", "test password")
    ws.hosts = [Host(name=name, address=f"192.0.2.{i}") for i, name in enumerate("ABCDE", 1)]
    ws.save()
    windows = []

    def open_window():
        window = MainWindow(Workspace.open(ws.path, "test password"), settings=settings)
        windows.append(window)
        window.show()
        app.processEvents()
        return window

    yield app, open_window
    for window in windows:
        if not window.store._closed:
            window.close()
        window.deleteLater()
    app.processEvents()


def test_session_prompts_open_over_the_window_showing_it(lab, monkeypatch):
    app, open_window = lab
    window = open_window()
    for host in window.workspace.hosts[:2]:
        window.open_terminal(host)
    docked, separate = window.sessions
    popout = window.session_area.pop_out(separate)
    parents = []
    monkeypatch.setattr(QMessageBox, "question", lambda parent, *_: parents.append(parent) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, *_: parents.append(parent))
    monkeypatch.setattr(QMessageBox, "exec", lambda prompt: parents.append(prompt.parentWidget()) or 0)
    for pane, owner in ((docked, window), (separate, popout)):
        # Approving a key that cannot be read also reports that it was not saved.
        pane.worker.host_key.emit("SHA256:synthetic", "not a key")
        assert parents == [owner, owner]
        pane.worker.changed_host_key.emit(ChangedHostKey("changed", fingerprint="SHA256:new", public_key="new"))
        pane.worker.changed_host_key.emit(ChangedHostKey("revoked"))
        assert parents == [owner] * 4
        parents.clear()
    # File transfers have no window of their own.
    window.confirm_key(window.workspace.hosts[0], "SHA256:synthetic", "not a key")
    assert parents == [window, window]
    parents.clear()

    restored = Placeholder(window, window.workspace.hosts[2].id)
    window.session_area.insert(restored)
    popout = window.session_area.pop_out(restored)
    monkeypatch.setattr("pint_terminal.app.SessionPane", lambda *_: (_ for _ in ()).throw(OSError("Synthetic failure")))
    restored.action.click()
    assert parents == [popout]


@pytest.mark.parametrize("separate", [False, True])
def test_paste_question_stays_with_its_session_and_can_be_switched_off(lab, monkeypatch, separate):
    app, open_window = lab
    window = open_window()
    window.open_terminal(window.workspace.hosts[0])
    pane, = window.sessions
    owner = window.session_area.pop_out(pane) if separate else window
    sent, questions = [], []
    monkeypatch.setattr(pane.worker, "send", sent.append)
    monkeypatch.setattr(pane.terminal, "accepts_input", lambda: True)
    app.clipboard().setText("show version\nreload\n")

    def paste(button, *, remember=False, during=lambda: None):
        def answer():
            prompt = QApplication.activeModalWidget()
            questions.append(prompt)
            assert prompt.parentWidget() is owner and prompt.defaultButton() is prompt.button(QMessageBox.Cancel)
            assert prompt.text() == "Paste 2 lines into A?" and prompt.detailedText() == "show version\nreload\n"
            prompt.checkBox().setChecked(remember)
            during()
            if button:
                next(b for b in prompt.buttons() if b.text().replace("&", "") == button).click()
            closed.append(not prompt.isVisible())
            prompt.reject()
        closed = []
        QTimer.singleShot(0, answer)
        pane.terminal.paste()
        app.processEvents()
        return closed == [True]

    assert paste("Cancel", remember=True) and sent == [] and window.settings.value(PASTE_KEY) is None
    # The question goes with the connection it was about.
    assert paste(None, during=lambda: pane.worker.status.emit("Reconnecting")) and sent == []
    pane.worker.status.emit("Connected")
    assert paste("Paste") and sent == ["show version\rreload\r"]
    assert paste("Paste", remember=True) and len(sent) == 2 and len(questions) == 4
    pane.terminal.paste()
    assert len(sent) == 3 and window.settings.value(PASTE_KEY, type=bool) is False
    dialog = SettingsDialog(window, window.settings)
    assert not dialog.ask_paste.isChecked()
    dialog.ask_paste.click()
    assert window.settings.value(PASTE_KEY, type=bool) is True
    assert paste("Cancel") and len(sent) == 3


@pytest.mark.parametrize("swap", [False, True])
def test_dock_all_after_restore_appends_collapsed_group_in_original_order(lab, swap):
    app, open_window = lab
    window = open_window()
    area = window.session_area
    for host in window.workspace.hosts:
        window.open_terminal(host)
    a, b, c, d, e = window.sessions
    for pane in (b, c, d):
        area.move_other(pane)
    if swap:
        area.swap_sides()
    # Interleave a removal from the surviving group with three from the other.
    for pane in (b, a, d, c):
        area.pop_out(pane)
    app.processEvents()
    area.save_button.click()
    assert window.close()
    restored = open_window()
    area = restored.session_area
    assert len(area.detached) == 4 and not restored.sessions
    next(iter(area.detached)).action.click()
    area.dock_all()
    app.processEvents()
    tabs = area.surviving_group()
    assert not area.detached and not area.split()
    assert [tabs.widget(i).name for i in range(tabs.count())] == list("AEBCD")


@pytest.mark.parametrize("wide_label", [False, True])
def test_new_popout_fits_work_area_on_first_show(lab, wide_label):
    app, open_window = lab
    window = open_window()
    available = window.screen().availableGeometry()
    window.resize(available.width() + 500, available.height() + 300)
    window.open_terminal(window.workspace.hosts[0])
    app.processEvents()
    pane, = window.sessions
    assert pane.width() > available.width()
    if wide_label:
        # Reproduce wide platform glyphs even on systems with compact fonts.
        glyph = max(1, pane.recording_label.fontMetrics().horizontalAdvance("W"))
        pane.recording_label.setText("W" * (available.width() // glyph + 1))
        app.processEvents()
    popup = window.session_area.pop_out(pane)
    app.processEvents()
    assert available.contains(popup.frameGeometry())
    assert pane.disconnect_button.isVisible() and pane.rect().contains(pane.disconnect_button.geometry())
    if wide_label:
        assert pane.recording_label.isHidden()


def test_windows_new_device_shortcut_cannot_send_to_popout(lab, monkeypatch):
    app, open_window = lab
    window = open_window()
    sent = []
    monkeypatch.setattr(SessionWorker, "send", lambda worker, data: sent.append(data))
    monkeypatch.setattr("pint_terminal.terminal.sys", SimpleNamespace(platform="win32"))
    window.open_terminal(window.workspace.hosts[0])
    pane, = window.sessions
    popup = window.session_area.pop_out(pane)
    popup.activateWindow()
    pane.terminal.setFocus()
    app.processEvents()
    assert pane.terminal.hasFocus()
    QTest.keyClick(pane.terminal, Qt.Key_N, Qt.ControlModifier | Qt.ShiftModifier)
    assert not sent
    QTest.keyClick(pane.terminal, Qt.Key_N, Qt.ControlModifier)
    assert sent == ["\x0e"]


@pytest.mark.parametrize("leave", ["close", "dock back", "dock all"])
def test_dialog_over_the_main_window_does_not_stop_docking(lab, leave):
    app, open_window = lab
    window = open_window()
    window.open_terminal(window.workspace.hosts[0])
    pane, = window.sessions
    area = window.session_area
    popout = area.pop_out(pane)
    # Update details block the main window and leave separate windows usable.
    update = QDialog(window)
    update.open()
    app.processEvents()
    assert QApplication.activeModalWidget() is update
    if leave == "close":
        assert popout.close()
    elif leave == "dock back":
        pane.pop_button.click()
    else:
        area.dock_all()
    assert not area.detached and pane.window() is window
    update.reject()
    app.processEvents()


def test_window_stays_while_a_question_is_open_over_it(tmp_path):
    # Qt deletes a question along with its window. In a separate process, a crash fails only this test.
    probe = """
from pathlib import Path
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from pint_terminal.app import MainWindow, SessionWorker, demo_workspace

app = QApplication([])
home = Path(sys.argv[1])
Path.home = classmethod(lambda cls: home)
SessionWorker.start = lambda worker: worker.status.emit("Connected")
SessionWorker.isRunning = lambda worker: not worker._stop.is_set()
main = MainWindow(demo_workspace(home))
main.show()
area = main.session_area
main.open_terminal(main.workspace.hosts[0])
pane, = main.sessions
seen = []

def interrupt(popout, close):
    question = QApplication.activeModalWidget()
    close(popout)
    seen.append(question.parentWidget() is popout and popout.isVisible() and pane.window() is popout)
    QTimer.singleShot(100, question.reject)

def confirm():
    question = QApplication.activeModalWidget()
    question.button(QMessageBox.Yes).click()

def ask(during):
    popout = area.pop_out(pane)
    QTimer.singleShot(50, lambda: during(popout))
    pane.worker.host_key.emit("SHA256:synthetic", "not a key")

def run():
    for close in (lambda popout: popout.close(), lambda popout: area.dock(pane), lambda popout: area.dock_all()):
        ask(lambda popout: interrupt(popout, close))
        seen.append(area.dock(pane))
    QTimer.singleShot(300, confirm)  # Close the workspace.
    ask(lambda popout: app.quit())
    seen.append("quit")

QTimer.singleShot(0, run)
QTimer.singleShot(8000, lambda: app.exit(2))
assert app.exec() == 0
assert seen == [True] * 6 + ["quit"], seen
assert not area.detached and main.store._closed and not main.isVisible()
"""
    subprocess.run([sys.executable, "-B", "-c", probe, str(tmp_path)], check=True,
                   cwd=Path(__file__).resolve().parents[1], timeout=20,
                   env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))


def test_application_quit_preserves_popouts_on_cancel_then_locks_once(tmp_path):
    # A real application Quit needs its own event loop away from pytest's widgets.
    probe = """
from pathlib import Path
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from pint_terminal.app import MainWindow, SessionWorker, demo_workspace

app = QApplication([])
home = Path(sys.argv[1])
Path.home = classmethod(lambda cls: home)
SessionWorker.start = lambda worker: worker.status.emit("Connected")
SessionWorker.isRunning = lambda worker: not worker._stop.is_set()
main = MainWindow(demo_workspace(home))
main.show()
area = main.session_area
for host in main.workspace.hosts[:2]:
    main.open_terminal(host)
    area.pop_out(main.sessions[-1])
owners = dict(area.detached)
prompts, retained = [], []

def answer(parent, title, *args):
    prompts.append(title)
    if len(prompts) == 1:
        app.quit()  # A second Quit arriving during the confirmation.
        return QMessageBox.No
    return QMessageBox.Yes

def retry():
    retained.append(area.detached == owners and main.isVisible() and all(
        win.isVisible() and pane.window() is win and pane.worker.isRunning()
        for pane, win in owners.items()))
    app.quit()

QMessageBox.question = answer
QTimer.singleShot(0, app.quit)
QTimer.singleShot(100, retry)
QTimer.singleShot(5000, lambda: app.exit(2))
assert app.exec() == 0
assert retained == [True] and prompts == ["Close workspace", "Close workspace"]
assert not area.detached and main.store._closed and not main.isVisible()
"""
    subprocess.run([sys.executable, "-B", "-c", probe, str(tmp_path)], check=True,
                   cwd=Path(__file__).resolve().parents[1], timeout=20,
                   env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
