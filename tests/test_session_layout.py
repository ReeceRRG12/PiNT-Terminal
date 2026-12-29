"""Disconnected layout round trips with isolated encrypted workspaces."""

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from pint_terminal.app import MainWindow, SessionWorker
from pint_terminal.models import Host
from pint_terminal.session_layout import KEY, Placeholder, snapshot, valid
from pint_terminal.theme import apply_theme
from pint_terminal.vault import Workspace


@pytest.fixture
def lab(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    warnings, starts, windows = [], [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, text: warnings.append(title))
    monkeypatch.setattr(SessionWorker, "start", lambda worker: starts.append(worker.host.id))
    workspace = Workspace.create(tmp_path / "layout.pint", "layout test key")
    workspace.hosts = [
        Host(name="Sample device", address="192.0.2.1", username="private-user", password="private-password"),
        Host(name="Sample device", address="192.0.2.2", protocol="telnet"),
        Host(name="Local console", protocol="serial", address="COM7"),
    ]
    workspace.save()
    settings = QSettings(str(tmp_path / "layout.ini"), QSettings.IniFormat)

    def show(ws):
        window = MainWindow(ws, settings=settings)
        windows.append(window)
        window.show()
        window.activateWindow()
        app.processEvents()
        return window

    app.sendPostedEvents(None, QEvent.DeferredDelete)
    apply_theme(app)
    yield app, workspace, show, starts, warnings
    for window in windows:
        if not window.store._closed:
            window.close()
        window.deleteLater()
        app.sendPostedEvents(window, QEvent.DeferredDelete)
    app.processEvents()
    apply_theme(app)
    assert settings.allKeys() == []


def test_save_layout_and_restore_encrypted_bundle_without_connections(lab, tmp_path):
    app, ws, show, starts, warnings = lab
    window = show(ws)
    window.resize(1100, 720)
    area = window.session_area
    for host in [*ws.hosts, ws.hosts[1], ws.hosts[2]]:
        window.open_terminal(host)
    a, b, c, d, e = window.sessions
    a.receive("private output\r\n")
    a.find_input.setText("private search")
    area.move_other(b)
    area.move_other(c)
    area.first.tabBar().moveTab(0, 1)
    area.swap_sides()
    popup = area.pop_out(e)
    # Offscreen font metrics can raise the minimum width of the session controls.
    app.processEvents()
    rect = [25, 54, max(540, popup.minimumWidth()), 360]
    popup.setGeometry(*rect)
    app.processEvents()
    area.splitter.setSizes([365, 452])
    area.second.setCurrentIndex(0)
    app.processEvents()
    assert KEY not in ws.settings
    area.save_button.click()
    data = ws.settings[KEY]
    assert data["groups"] == [
        {"tabs": [b.profile_id, c.profile_id], "current": 0},
        {"tabs": [d.profile_id, a.profile_id], "current": 1},
    ]
    assert data["windows"] == [{"profile": e.profile_id, "side": 1, "index": 2, "rect": rect}]
    assert data["main"][2:] == [1100, 720] and data["widths"][0] < data["widths"][1]
    assert all(secret not in json.dumps(data) for secret in (
        "private", "192.0.2", "Sample device", "COM7", a.session_id, "password", "username", "key_path"))
    assert Workspace.open(ws.path, "layout test key").settings[KEY] == data
    area.dock(e)
    assert window.close()
    assert ws.settings[KEY] == data  # Only an explicit save replaces the snapshot.
    bundle = ws.export_bundle(tmp_path / "backup.pintbundle")
    for path in (ws.path, bundle):
        raw = path.read_bytes()
        assert KEY.encode() not in raw and a.profile_id.encode() not in raw and b"private output" not in raw
    imported = Workspace.import_bundle(bundle, tmp_path / "restored.pint", "layout test key")
    starts.clear()
    restored = show(imported)
    area = restored.session_area
    assert not starts and not restored.sessions and not warnings
    assert len(restored.store.list_sessions()) == 5
    assert restored.store.read_output(a.session_id) == ["private output\r\n"]
    assert snapshot(area)["groups"] == data["groups"]
    assert area.splitter.sizes() == pytest.approx(data["widths"], abs=2)
    placeholder, = area.detached
    popup = area.detached[placeholder]
    assert popup.isVisible() and popup.screen().availableGeometry().contains(popup.frameGeometry())
    assert popup.geometry().getRect() == tuple(rect)
    assert isinstance(placeholder, Placeholder) and not hasattr(placeholder, "worker")
    placeholder.action.click()
    app.processEvents()
    assert popup.centralWidget() is restored.sessions[0]
    assert starts == [e.profile_id]
    popup.close()
    assert area.tabs_for(restored.sessions[0]) is area.second
    area.first.currentWidget().action.click()
    assert area.first.currentWidget() is restored.sessions[1]
    assert starts == [e.profile_id, b.profile_id]
    assert len(restored.store.list_sessions()) == 7 and not warnings
    area.forget_button.click()
    assert KEY not in Workspace.open(imported.path, "layout test key").settings
    assert len(restored.sessions) == 2 and area.split()


def test_removed_device_and_quick_connect_do_not_guess_another_target(lab):
    app, ws, show, starts, warnings = lab
    window = show(ws)
    a, b, _ = ws.hosts
    window.open_terminal(a)
    window.open_terminal(Host(name="One-off", protocol="telnet", address="192.0.2.2"))
    window.open_terminal(b)
    area = window.session_area
    area.pop_out(window.sessions[1])
    area.save_button.click()
    assert ws.settings[KEY]["windows"][0]["profile"] is None
    assert window.close()
    ws.hosts.remove(a)
    ws.save()
    starts.clear()
    window = show(Workspace.open(ws.path, "layout test key"))
    area = window.session_area
    assert area.first.widget(0).action.text() == "Open vault"
    assert next(iter(area.detached)).action.text() == "Open vault"
    assert area.first.widget(1).action.text() == "Connect"
    window.workspace.hosts[0].address = "192.0.2.99"
    area.first.widget(1).action.click()
    assert warnings == ["Saved device changed"]
    assert not starts and not window.sessions
    window.close_session(0)
    assert area.first.count() == 1
    area.dock_all()
    app.processEvents()
    assert area.first.count() == 2 and not area.detached


def test_old_workspace_and_failed_layout_save_leave_settings_intact(lab, monkeypatch):
    app, ws, show, starts, warnings = lab
    ws.settings.update(window_size=[1175, 749], last_page=1)
    window = show(ws)
    assert window.width() == 1175 and window.pages.currentIndex() == 1
    assert not starts and not window.sessions and window.session_empty.isVisible()
    area = window.session_area
    assert not area.forget_button.isVisible()
    window.open_terminal(ws.hosts[0])
    old = dict(ws.settings)

    def failed():
        raise OSError("disk unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(ws, "save", failed)
        area.save_button.click()
        assert ws.settings == old and not area.forget_button.isVisible()
    area.save_button.click()
    assert area.forget_button.isVisible()
    saved = ws.settings[KEY]
    with monkeypatch.context() as patch:
        patch.setattr(ws, "save", failed)
        area.forget_button.click()
        assert ws.settings[KEY] == saved and area.forget_button.isVisible()
    assert warnings == ["Cannot save layout"] * 2


def test_invalid_layout_is_inert_and_can_be_removed(lab):
    app, ws, show, starts, warnings = lab
    ws.settings[KEY] = {"version": 1, "groups": [{}, {}], "windows": [], "widths": [10, 1]}
    window = show(ws)
    area = window.session_area
    assert not starts and not window.sessions and not area.detached
    assert "Could not restore" in window.statusBar().currentMessage()
    area.forget_button.click()
    assert KEY not in ws.settings
    sample = snapshot(area)
    assert valid(sample)
    for change in (dict(groups=[None, None]), dict(windows=[{"side": -1, "index": 0}]),
                   dict(windows=[None] * 33), dict(widths=[True, -3]), dict(version=2)):
        assert not valid(dict(sample, **change))


def test_all_detached_restore_and_narrow_controls_in_every_theme(lab):
    app, ws, show, starts, warnings = lab
    window = show(ws)
    window.resize(1100, 720)
    area = window.session_area
    for host in ws.hosts[:2]:
        window.open_terminal(host)
    a, b = window.sessions
    b.move_button.click()
    a.show_find()
    b.show_find()
    for theme in ("pint", "daylight", "iris", "ember"):
        apply_theme(app, theme)
        window.update_appearance(True)
        area.adjust_split(-60)
        a.terminal.setFocus()
        app.processEvents()
        assert area.split() and a.badge.property("active") and not b.badge.property("active")
        for pane in window.sessions:
            assert pane.isVisible() and pane.rect().contains(pane.disconnect_button.geometry())
            assert pane.terminal.height() > 100 and pane.find_input.width() > 60
        QTest.keyClick(a.terminal, Qt.Key_Right, Qt.ControlModifier | Qt.ShiftModifier)
        app.processEvents()
        assert area.splitter.sizes()[0] > 356
    area.pop_out(a)
    area.pop_out(b)
    app.processEvents()
    assert area.empty.isVisible() and area.windows_button.isVisible()
    area.save_button.click()
    assert window.close()
    starts.clear()
    restored = show(Workspace.open(ws.path, "layout test key"))
    area = restored.session_area
    assert area.dock_all_button.isVisible() and len(area.detached) == 2
    assert all(win.isVisible() for win in area.detached.values())
    area.dock_all_button.click()
    app.processEvents()
    assert not area.empty.isVisible() and not area.detached and not starts and not warnings
    assert area.surviving_group().count() == 2


def test_numbered_preview_stays_offline_and_stops_after_160_lines(lab):
    from pint_terminal.app import SessionPane

    app, ws, show, starts, warnings = lab
    window = show(ws)
    area = window.session_area
    window.show_page(1)
    for end, host in zip("AB", ws.hosts):
        pane = SessionPane(window, host, demo=True, demo_end=end)
        window.sessions.append(pane)
        area.insert(pane)
        pane.output_timer.stop()
    a, b = window.sessions
    area.move_other(b)
    for batch in range(40):
        if batch == 10:
            popup = area.pop_out(b)
            popup.resize(560, 400)
        if batch == 25:
            popup.close()
        for pane in (a, b):
            pane.output_timer.timeout.emit()
    assert not starts and not warnings
    for pane in (a, b):
        assert not pane.output_timer.isActive() and pane.demo_line == 160
        text = "".join(window.store.read_output(pane.session_id))
        expected = [f"{pane.demo_end}-{i:04d}  link up   errors 0" for i in range(160)]
        assert text.splitlines()[-160:] == expected
        pane.terminal.select_all()
        assert pane.terminal.selected_text().splitlines()[-160:] == expected
    assert all(record["ended"] for record in window.store.list_sessions())
