"""Launch, unlock and confirmation checks. No user's settings or workspace."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from pint_terminal import __version__, app, handoff
from pint_terminal.handoff import ConnectRequest
from pint_terminal.vault import Workspace


@pytest.mark.parametrize("protocol, address", [
    ("ssh", "192.0.2.10"), ("telnet", "198.51.100.22"), ("ssh", "2001:db8::10"),
    ("telnet", "fe80::A%en0"), ("ssh", "fe80::1%12"), ("ssh", "::ffff:192.0.2.10"),
])
def test_cli_and_local_request_agree(protocol, address):
    request = app.parse_options(["--connect", protocol, address]).connect
    assert request == ConnectRequest(protocol, address) == ConnectRequest.decode(request.encode())


@pytest.mark.parametrize("tail", [
    [], ["ssh"], ["ssh 192.0.2.1"], ["SSH", "192.0.2.1"], ["ftp", "192.0.2.1"],
    ["ssh", "router"], ["ssh", "user@192.0.2.1"], ["ssh", "192.0.2.1:22"], ["ssh", "127.1"],
    ["ssh", "192.0.2.999"], ["ssh", "192.0.2.1%en0"], ["ssh", "[::1]"], ["ssh", "::1%"],
    ["ssh", "::1%en0%en1"], ["ssh", "fe80::1%en0/1"], ["ssh", "::1%en0\x00"],
    ["ssh", "::1%en0\n"], ["ssh", "192.0.2.1\r"], ["ssh", "::1%en\t0"], ["ssh", " ::1"],
    ["ssh", "fe80::1%" + "x" * 65536], ["ssh", "192.0.2.1", "--demo"],
    ["ssh", "192.0.2.1", "--connect", "ssh", "192.0.2.2"], ["ssh", "--help"],
    ["telnet", "192.0.2.1", "--page", "0"], ["ssh", "::1", "--screenshot", "file"],
], ids=lambda arg: str(arg)[:50])
def test_invalid_launch_is_refused_before_gui(tail):
    with pytest.raises(SystemExit) as error:
        app.main(["--connect", *tail])
    assert error.value.code == 2
    if len(tail) == 2:
        with pytest.raises(ValueError):
            ConnectRequest.decode((" ".join(tail) + "\n").encode())


@pytest.mark.parametrize("prefix", [["--con"], ["--connect=ssh"], ["--demo", "--connect"],
                                    ["--page", "0", "--connect"]])
def test_no_implicit_flags_or_mixed_modes(prefix):
    with pytest.raises(SystemExit) as error:
        app.parse_options([*prefix, "ssh", "192.0.2.10"])
    assert error.value.code == 2


def test_ordinary_and_demo_options():
    assert app.parse_options([]).connect is None
    demo = app.parse_options(["--demo", "--page", "4", "--screenshot", "out.png"])
    assert demo.connect is None and demo.page == 4 and demo.screenshot == Path("out.png")


@pytest.mark.parametrize("platform,frozen", [("win32", True), ("win32", False), ("darwin", True)])
def test_only_packaged_windows_registers_native_strings(platform, frozen, tmp_path, monkeypatch):
    path = tmp_path / "PiNT Terminal.exe"
    settings = QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat)
    settings.setValue("last_workspace", "unchanged")
    monkeypatch.setattr(handoff, "sys", SimpleNamespace(platform=platform, frozen=frozen, executable=str(path)))
    handoff.register_executable(settings)
    saved = QSettings(settings.fileName(), QSettings.IniFormat)
    if platform == "win32" and frozen:
        assert saved.value("executable") == str(path)
        assert saved.value("version") == __version__
    else:
        assert not saved.contains("executable") and not saved.contains("version")
    assert saved.value("last_workspace") == "unchanged"


@pytest.mark.skipif(sys.platform == "win32", reason="Unix socket directory")
def test_socket_directory_must_be_private_and_not_a_link(tmp_path, monkeypatch):
    monkeypatch.setattr(handoff, "QDir", SimpleNamespace(tempPath=lambda: str(tmp_path)))
    root = handoff._directory()
    assert root.stat().st_mode & 0o077 == 0
    root.chmod(0o755)
    with pytest.raises(OSError):
        handoff._directory()
    root.rmdir()
    root.symlink_to(tmp_path)
    with pytest.raises(OSError):
        handoff._directory()


@pytest.fixture(scope="module")
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def unlocked(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    workspace = Workspace.create(tmp_path / "lab.pint", "test passphrase")
    window = app.MainWindow(workspace)
    window.show()
    welcome = QDialog()
    calls = []
    monkeypatch.setattr(window, "open_terminal", calls.append)
    yield welcome, window, calls
    window.close()
    welcome.close()
    welcome.deleteLater()
    window.deleteLater()
    qt_app.processEvents()


@pytest.mark.parametrize("later", [False, True])
def test_cold_request_waits_and_newest_wins_while_locked(unlocked, qt_app, later):
    welcome, window, calls = unlocked
    welcome.show()
    prompts = app.ConnectionPrompts(welcome, ConnectRequest("ssh", "192.0.2.1"))
    if later:
        prompts.receive(ConnectRequest("ssh", "192.0.2.2"))
        prompts.receive(ConnectRequest("telnet", "fe80::10%en0"))
    qt_app.processEvents()
    assert prompts.dialog is None and not calls
    welcome.accept()
    prompts.unlocked(window)
    qt_app.processEvents()
    dialog = prompts.dialog
    assert dialog.isVisible() and not calls
    assert dialog.address.text() == ("fe80::10%en0" if later else "192.0.2.1")
    dialog.reject()
    qt_app.processEvents()
    prompts.present()
    assert not calls and prompts.dialog is None and prompts.pending is None


def test_running_window_restored_and_no_session_before_confirm(unlocked, qt_app):
    welcome, window, calls = unlocked
    prompts = app.ConnectionPrompts(welcome, None)
    prompts.unlocked(window)
    window.showMinimized()
    qt_app.processEvents()
    assert prompts.dialog is None
    prompts.receive(ConnectRequest("ssh", "192.0.2.10"))
    qt_app.processEvents()
    assert not window.isMinimized() and prompts.dialog.isVisible()
    prompts.dialog.username.setText("manual")
    assert not calls
    prompts.dialog.connect_button.click()
    qt_app.processEvents()
    assert prompts.dialog is None and prompts.pending is None
    assert len(calls) == 1 and calls[0].address == "192.0.2.10" and calls[0].username == "manual"
    assert not window.workspace.hosts


def test_another_address_cannot_retarget_a_partly_entered_login(unlocked, qt_app):
    welcome, window, calls = unlocked
    prompts = app.ConnectionPrompts(welcome, None)
    prompts.unlocked(window)
    prompts.receive(ConnectRequest("ssh", "192.0.2.10"))
    prompts.dialog.password.setText("test-only")
    prompts.receive(ConnectRequest("ssh", "192.0.2.11"))
    assert prompts.dialog.address.text() == "192.0.2.10"
    prompts.dialog.reject()
    qt_app.processEvents()
    assert prompts.dialog.address.text() == "192.0.2.11" and not prompts.dialog.password.text()
    prompts.dialog.reject()
    assert not calls and prompts.dialog is None and prompts.pending is None


def test_main_passes_cold_request_through_welcome_and_closes_listener(qt_app, tmp_path, monkeypatch):
    workspace = Workspace.create(tmp_path / "handoff.pint", "sample passphrase")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    monkeypatch.setattr(app, "QSettings", lambda: settings)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    state = []
    original = app.Handoff

    class Listener(original):
        def start(self, request):
            state.append(("start", request))
            return False

        def close(self):
            state.append("close")

    def unlock(welcome):
        state.append("welcome")
        assert not any(isinstance(w, app.ConnectDialog) and w.isVisible() for w in qt_app.topLevelWidgets())
        welcome.finish(workspace)
        return welcome.result()

    def event_loop():
        qt_app.processEvents()
        prompt = qt_app.activeModalWidget()
        assert isinstance(prompt, app.ConnectDialog)
        state.append(("dialog", prompt.request))
        window = prompt.parentWidget()
        prompt.reject()
        assert not window.sessions and not workspace.hosts
        window.close()
        return 0

    monkeypatch.setattr(app, "Handoff", Listener)
    monkeypatch.setattr(app.Welcome, "exec", unlock)
    monkeypatch.setattr(qt_app, "exec", event_loop)
    before = qt_app.organizationName(), qt_app.applicationName(), qt_app.windowIcon(), qt_app.styleSheet()
    try:
        assert app.main(["--connect", "ssh", "192.0.2.10"]) == 0
        req = ConnectRequest("ssh", "192.0.2.10")
        assert state == [("start", req), "welcome", ("dialog", req), "close"]
    finally:
        qt_app.setOrganizationName(before[0])
        qt_app.setApplicationName(before[1])
        qt_app.setWindowIcon(before[2])
        qt_app.setStyleSheet(before[3])


def test_two_normal_launches_open_independent_workspaces(qt_app, tmp_path, monkeypatch):
    import tempfile

    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    monkeypatch.setattr(app, "QSettings", lambda: settings)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    windows = []

    def choose(welcome):
        workspace = Workspace.create(tmp_path / f"site-{len(windows)}.pint", "sample passphrase")
        welcome.finish(workspace)
        return welcome.result()

    def event_loop():
        qt_app.processEvents()
        window, = [w for w in qt_app.topLevelWidgets()
                   if isinstance(w, app.MainWindow) and w.isVisible() and w not in windows]
        windows.append(window)
        assert not qt_app.activeModalWidget() and not window.sessions
        if len(windows) == 1:
            assert app.main([]) == 0
            assert window.isVisible() and not window.store._closed
        else:
            assert [w.workspace.path.stem for w in windows] == ["site-0", "site-1"]
            assert all(w.isVisible() and not w.store._closed for w in windows)
        window.close()
        return 0

    monkeypatch.setattr(app.Welcome, "exec", choose)
    monkeypatch.setattr(qt_app, "exec", event_loop)
    before = qt_app.organizationName(), qt_app.applicationName(), qt_app.windowIcon(), qt_app.styleSheet()
    try:
        with tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None) as folder:
            monkeypatch.setattr(handoff, "_directory", lambda: Path(folder))
            assert app.main([]) == 0
            assert len(windows) == 2 and not list(Path(folder).glob("*.receiver"))
    finally:
        qt_app.setOrganizationName(before[0])
        qt_app.setApplicationName(before[1])
        qt_app.setWindowIcon(before[2])
        qt_app.setStyleSheet(before[3])
