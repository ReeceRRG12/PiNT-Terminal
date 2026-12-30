"""Synthetic workspaces for the external connection confirmation."""

from copy import deepcopy
from dataclasses import replace
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QLineEdit, QMessageBox

from pint_terminal.connect_dialog import ConnectDialog
from pint_terminal.handoff import ConnectRequest
from pint_terminal.models import Group, Host
from pint_terminal.vault import Workspace


@pytest.fixture(scope="module")
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def form(qt_app, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: pytest.fail(text))

    def create(*hosts, protocol="ssh", address="192.0.2.10"):
        groups = [Group("North", "group-user", "group-secret", "north.pem"),
                  Group("South", "other-user", "other-secret"),
                  Group("Ungrouped", "default-user", "default-secret")]
        workspace = Workspace(tmp_path / "sample.pint", b"", b"", list(hosts), {}, groups)
        dialog = ConnectDialog(None, workspace, ConnectRequest(protocol, address))
        opened.append(dialog)
        dialog.show()
        qt_app.processEvents()
        return dialog

    yield create
    for dialog in opened:
        dialog.close()
        dialog.deleteLater()
    qt_app.processEvents()


def test_unmatched_request_never_uses_a_group_or_another_protocol(form):
    dialog = form(
        Host(name="Another address", group="North", address="192.0.2.11", inherit_credentials=True),
        Host(name="Hostname", group="North", address="switch.example", inherit_credentials=True),
        Host(name="Other service", group="South", address="192.0.2.10", protocol="sftp", inherit_credentials=True),
        Host(name="Legacy", group="South", address="192.0.2.10", protocol="telnet", inherit_credentials=True),
    )
    assert dialog.address.text() == "192.0.2.10" and dialog.address.isReadOnly()
    assert dialog.port.value() == 22
    assert dialog.profile.count() == 1 and not dialog.profile.isVisible()
    assert dialog.host() is None
    QTest.keyClick(dialog.username, Qt.Key_Return)
    assert dialog.isVisible() and dialog.host() is None
    dialog.connect_button.click()
    assert dialog.result() == QDialog.Accepted
    host = dialog.workspace.resolve_host(dialog.host())
    assert (host.address, host.port, host.protocol) == ("192.0.2.10", 22, "ssh")
    assert not host.inherit_credentials and not host.auto_reconnect
    assert not (host.username or host.password or host.key_path)


@pytest.mark.parametrize("index, expected", [
    (1, ("group-user", "group-secret", "north.pem", 2222)),
    (2, ("local-user", "local-secret", "", 22)),
])
def test_same_ip_requires_explicit_choice_by_group_and_device(form, index, expected):
    dialog = form(
        Host(name="Core", group="North", address="192.0.2.10", port=2222, inherit_credentials=True),
        Host(name="Core", group="South", address="192.0.2.10", username="local-user", password="local-secret"),
    )
    before = deepcopy(dialog.workspace.hosts)
    assert dialog.profile.currentIndex() == 0
    assert [dialog.profile.itemText(i) for i in (1, 2)] == ["North / Core", "South / Core"]
    assert not (dialog.username.text() or dialog.password.text() or dialog.key.text())
    dialog.profile.setCurrentIndex(index)
    assert not dialog.password.isVisible() and not dialog.password.text()
    assert not dialog.port.isEnabled() and dialog.port.value() == expected[-1]
    assert dialog.host() is None
    dialog.connect_button.click()
    session = dialog.host()
    assert (session.username, session.password, session.key_path, session.port) == expected
    assert not session.inherit_credentials and session.id not in {h.id for h in before}
    assert dialog.workspace.hosts == before


def test_switching_back_to_manual_cannot_leave_saved_details(form):
    dialog = form(Host(name="Edge", group="North", address="192.0.2.10", port=2222, inherit_credentials=True))
    dialog.port.setValue(2022)
    dialog.username.setText(" operator ")
    dialog.password.setText(" typed\n")
    dialog.password_toggle.click()
    dialog.profile.setCurrentIndex(1)
    dialog.profile.setCurrentIndex(0)
    assert dialog.password.echoMode() == QLineEdit.Password
    assert dialog.port.isEnabled() and dialog.port.value() == 2022
    dialog.connect_button.click()
    host = dialog.host()
    assert (host.username, host.password, host.key_path, host.port) == ("operator", " typed", "", 2022)
    assert len(dialog.workspace.hosts) == 1 and not dialog.workspace.path.exists()


def test_duplicate_names_offer_distinct_logins_without_copying_secrets(form):
    inherited = Host(name="Core", group="North", address="192.0.2.10", inherit_credentials=True)
    custom = Host(name="Core", group="North", address="192.0.2.10", username="operator",
                  password="device-secret", key_path="device.pem")
    dialog = form(inherited, custom, replace(custom, id="same-user", username="group-user"))
    assert dialog.profile.currentIndex() == 0
    titles = [dialog.profile.itemText(i) for i in (1, 2, 3)]
    assert len(set(titles)) == 3
    assert "group-user" in titles[0] and "Group" in titles[0]
    assert "operator" in titles[1] and "Custom" in titles[1]
    for i in (1, 2, 3):
        displayed = titles[i - 1] + dialog.profile.itemData(i, Qt.ToolTipRole) + repr(dialog.profile.itemData(i))
        assert "secret" not in displayed and ".pem" not in displayed
    dialog.profile.setCurrentIndex(2)
    dialog.workspace.hosts[1] = replace(custom, password="rotated")
    dialog.connect_button.click()
    assert dialog.host().username == "operator" and dialog.host().password == "rotated"


def test_identical_logins_require_a_vault_rename_but_other_ports_remain_available(form):
    host = Host(name="Core", group="North", address="192.0.2.10", username="admin")
    dialog = form(host, replace(host, id="same", password="different"), replace(host, id="other", port=2222))
    assert dialog.profile.count() == 2 and "2222" in dialog.profile.itemText(1)
    assert any("different names in the vault" in w.text() for w in dialog.findChildren(QLabel))
    assert dialog.host() is None


@pytest.mark.parametrize("change", ["user", "group", "source"])
def test_login_identity_is_rechecked_before_connect(form, monkeypatch, change):
    host = Host(name="Core", group="North", address="192.0.2.10",
                username="group-user", inherit_credentials=change == "group")
    dialog = form(host)
    dialog.profile.setCurrentIndex(1)
    if change == "group":
        dialog.workspace.find_group("North").username = "new"
    elif change == "user":
        host.username = "new"
    else:
        host.inherit_credentials = True  # The effective username is unchanged.
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog.connect_button.click()
    assert warnings and dialog.isVisible() and dialog.host() is None


def test_ipv6_matches_equivalent_spelling_but_never_another_interface(form):
    target = "fe80::1%en0"
    dialog = form(
        Host(name="Other port", address="fe80::1%en1", password="wrong"),
        Host(name="No scope", address="fe80::1", password="wrong"),
        Host(name="Right port", address="FE80:0:0:0:0:0:0:1%en0", password="right"),
        address=target,
    )
    assert dialog.profile.count() == 2
    assert dialog.address.text() == target
    dialog.profile.setCurrentIndex(1)
    dialog.connect_button.click()
    assert dialog.host().address == "FE80:0:0:0:0:0:0:1%en0"
    assert dialog.host().password == "right"


def test_changed_target_is_rechecked_before_resolving_saved_login(form, monkeypatch):
    device = Host(name="Core", address="192.0.2.10", group="North", inherit_credentials=True)
    dialog = form(device)
    dialog.profile.setCurrentIndex(1)
    device.address = "192.0.2.11"
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: warnings.append(text))
    monkeypatch.setattr(dialog.workspace, "resolve_host", lambda _: pytest.fail("Resolved wrong address"))
    dialog.connect_button.click()
    assert warnings and dialog.isVisible() and dialog.host() is None


def test_telnet_keeps_login_interactive_even_for_a_saved_device(form):
    dialog = form(Host(name="SSH", address="192.0.2.10", password="wrong"),
                  Host(name="Console", protocol="telnet", port=2323, group="North",
                       address="192.0.2.10", inherit_credentials=True), protocol="telnet")
    assert dialog.profile.count() == 2 and dialog.port.value() == 23
    dialog.profile.setCurrentIndex(1)
    dialog.connect_button.click()
    host = dialog.host()
    assert (host.name, host.protocol, host.port) == ("Console", "telnet", 2323)
    assert not (host.username or host.password or host.key_path or host.inherit_credentials)


@pytest.mark.parametrize("action", ["cancel", "escape", "close"])
def test_dismissing_a_selected_login_never_builds_a_connection(form, action):
    dialog = form(Host(name="Core", address="192.0.2.10", password="sample"))
    dialog.profile.setCurrentIndex(1)
    if action == "cancel":
        dialog.buttons.button(QDialogButtonBox.Cancel).click()
    elif action == "escape":
        QTest.keyClick(dialog, Qt.Key_Escape)
    else:
        dialog.close()
    assert dialog.result() == QDialog.Rejected and dialog.host() is None
    assert not dialog.isVisible()
