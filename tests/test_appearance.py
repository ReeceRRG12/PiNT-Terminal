"""Settings, motion and live appearance regression checks."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QAbstractAnimation, QSettings, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pint_terminal.app import MainWindow, SessionPane, demo_workspace
from pint_terminal.appearance import PASTE_KEY, SettingsDialog, reduced_motion, saved_theme
from pint_terminal.theme import DEFAULT_THEME, THEMES, apply_theme, current_theme


@pytest.fixture
def appearance(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    settings = QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat)
    settings.setValue("appearance/reduceMotion", False)
    apply_theme(app)
    window = MainWindow(demo_workspace(tmp_path), settings=settings)
    window.resize(1100, 720)
    window.show()
    app.processEvents()
    yield app, window, settings
    window.close()
    window.deleteLater()
    app.processEvents()
    apply_theme(app)


def test_settings_switch_live_and_restore_locally(appearance, monkeypatch):
    app, window, settings = appearance
    host = window.workspace.hosts[0]
    pane = SessionPane(window, host, demo=True)
    window.sessions.append(pane)
    window.session_tabs.addTab(pane, host.name)
    window.show_page(1)
    app.processEvents()
    pane.terminal.select_all()
    expected = pane.terminal.selected_text()
    assert "Gi1/0/4" in expected
    results = []

    def exercise(dialog):
        assert dialog.group.checkedButton().key == DEFAULT_THEME
        assert len(dialog.group.buttons()) == 4
        for choice in dialog.group.buttons():
            choice.click()
            app.processEvents()
            results.append(choice.key)
            assert current_theme() == THEMES[choice.key]
            assert app.palette().color(QPalette.Window) == QColor(current_theme().window)
            assert saved_theme(settings) == choice.key
            assert pane.terminal.selected_text() == expected
            assert window.pages.currentIndex() == 1
        dialog.reduce_motion.click()
        dialog.accept()

    monkeypatch.setattr(SettingsDialog, "exec", exercise)
    window.show_settings()
    assert set(results) == set(THEMES)
    assert window.reduce_motion and not window.host_tree.isAnimated()
    settings.sync()
    restored = QSettings(settings.fileName(), QSettings.IniFormat)
    assert saved_theme(restored) == results[-1]
    assert reduced_motion(restored)
    assert set(restored.allKeys()) == {"appearance/theme", "appearance/reduceMotion"}
    assert not any(key.startswith("appearance") for key in window.workspace.settings)
    window.close_session(0)
    assert window.session_empty.isVisible()


def test_navigation_motion_can_be_interrupted_or_disabled(appearance):
    app, window, settings = appearance
    sidebar = window.sidebar
    assert window.host_tree.isAnimated()
    for i in (4, 2, 3):
        sidebar.group.button(i).click()
        assert window.pages.currentIndex() == i
        assert sidebar.group.checkedId() == i
    assert sidebar.slide.state() == QAbstractAnimation.Running
    sidebar.slide.setCurrentTime(sidebar.slide.duration())
    assert sidebar.marker.geometry().center().y() == sidebar.group.button(3).geometry().center().y()
    window.update_appearance(True)
    QTest.mouseClick(sidebar.group.button(0), Qt.LeftButton)
    app.processEvents()
    assert window.pages.currentIndex() == 0
    assert not window.host_tree.isAnimated()
    assert sidebar.slide.state() == QAbstractAnimation.Stopped
    assert sidebar.marker.geometry().center().y() == sidebar.group.button(0).geometry().center().y()


def test_unknown_preference_and_demo_isolation(appearance):
    app, window, settings = appearance
    settings.setValue("appearance/theme", "unknown scheme")
    assert saved_theme(settings) == DEFAULT_THEME
    dialog = SettingsDialog(window, None)
    dialog.group.buttons()[-1].click()
    dialog.reduce_motion.click()
    dialog.ask_paste.click()
    assert not window.ask_before_paste and not settings.contains(PASTE_KEY)
    assert not SettingsDialog(window, None).ask_paste.isChecked()
    assert settings.value("appearance/theme") == "unknown scheme"
    assert not reduced_motion(settings)
    dialog.close()


def test_vault_details_escape_user_text(appearance):
    _, window, _ = appearance
    group = window.workspace.groups[0]
    group.username = "<b>Test & lab</b>"
    group.password = "never publish this value"
    window.select_vault_item(group.name, "group")
    window.update_details()
    assert group.username in window.detail_body.toPlainText()
    assert group.password not in window.detail_body.toPlainText()


def test_long_connection_values_wrap_without_clipping_or_changing_text(appearance):
    app, window, _ = appearance
    host = window.workspace.hosts[0]
    host.name = "Switch" * 18
    host.address = "core-" + "a" * 55 + ".example.org"
    window.workspace.groups[0].username = "user" * 25
    window.select_vault_item(host.id, "host")
    app.processEvents()
    assert window.width() == 1100
    assert window.detail_body.horizontalScrollBar().maximum() == 0
    assert host.address in window.detail_body.toPlainText()
    assert window.workspace.groups[0].username in window.detail_body.toPlainText()
