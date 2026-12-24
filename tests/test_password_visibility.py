"""Saved passwords are revealed only by an explicit dialog action."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit

from pint_terminal.dialogs import GroupDialog, HostDialog
from pint_terminal.models import Group, Host


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(params=["group", "device"])
def password_dialog(request, qt_app):
    if request.param == "group":
        dialog = GroupDialog(group=Group(name="Lab", password=" saved secret "))
    else:
        dialog = HostDialog(host=Host(name="Switch", address="192.0.2.1", password=" saved secret "))
    yield dialog
    dialog.reject()
    dialog.deleteLater()
    qt_app.processEvents()


def test_saved_password_can_be_shown_and_hidden_without_editing(password_dialog):
    dialog = password_dialog
    assert dialog.password.echoMode() == QLineEdit.Password
    assert not dialog.password_toggle.isChecked()
    assert dialog.password.displayText() != " saved secret "
    dialog.password_toggle.click()
    assert dialog.password.echoMode() == QLineEdit.Normal
    assert dialog.password.displayText() == " saved secret "
    assert dialog.password_toggle.text() == "Hide"
    assert dialog.password_toggle.accessibleName() == "Hide password"
    dialog.password_toggle.click()
    assert dialog.password.echoMode() == QLineEdit.Password
    assert dialog.password_toggle.text() == "Show"
    assert dialog.password_toggle.accessibleName() == "Show password"
    assert dialog.password.text() == " saved secret "


@pytest.mark.parametrize("action", ["save", "reject", "close"])
def test_finishing_dialog_masks_password_and_preserves_value(password_dialog, action, qt_app):
    dialog = password_dialog
    dialog.show()
    qt_app.processEvents()
    dialog.password_toggle.click()
    getattr(dialog, action)()
    assert dialog.password.echoMode() == QLineEdit.Password
    assert not dialog.password_toggle.isChecked()
    assert dialog.password.text() == " saved secret "
    if action == "save":
        assert dialog.result() == QDialog.Accepted
        saved = dialog.result_group if isinstance(dialog, GroupDialog) else dialog.result_host
        assert saved.password == " saved secret "
    else:
        assert dialog.result() == QDialog.Rejected


def test_switching_credential_source_hides_custom_password(qt_app):
    group = Group(name="Lab", password="distinct-group-secret")
    host = Host(name="Switch", address="192.0.2.1", group="Lab", password="custom password")
    dialog = HostDialog(host=host, groups=[group])
    dialog.show()
    qt_app.processEvents()
    dialog.password_toggle.click()
    dialog.credential_source.setCurrentText("Use group credentials")
    assert dialog.password.echoMode() == QLineEdit.Password
    assert not dialog.password_toggle.isChecked()
    assert not dialog.password_toggle.isEnabled()
    assert not dialog.password_toggle.isVisible()
    assert "open Edit group" in dialog.credential_note.text()
    assert "distinct-group-secret" not in dialog.credential_note.text()
    dialog.credential_source.setCurrentText("Custom credentials")
    assert dialog.password.echoMode() == QLineEdit.Password
    assert dialog.password_toggle.isEnabled()
    assert dialog.password_toggle.isVisible()
    assert dialog.password.text() == "custom password"
    assert group.password == "distinct-group-secret"
    assert host.password == "custom password"
    dialog.reject()
    dialog.deleteLater()


def test_moving_device_to_another_group_masks_custom_password(qt_app):
    groups = [Group(name="Lab"), Group(name="Office")]
    host = Host(name="Switch", address="192.0.2.1", group="Lab", password="custom password")
    dialog = HostDialog(host=host, groups=groups)
    dialog.password_toggle.click()
    dialog.group.setCurrentText("Office")
    assert dialog.password.echoMode() == QLineEdit.Password
    assert not dialog.password_toggle.isChecked()
    assert dialog.password.text() == "custom password"
    dialog.reject()
    dialog.deleteLater()


def test_pasted_line_break_is_not_saved_in_a_password(password_dialog):
    password_dialog.password.setText("")
    password_dialog.password.insert(" pasted secret\n")
    password_dialog.save()
    assert password_dialog.result() == QDialog.Accepted
    result = password_dialog.result_group if isinstance(password_dialog, GroupDialog) else password_dialog.result_host
    assert result.password == " pasted secret"
