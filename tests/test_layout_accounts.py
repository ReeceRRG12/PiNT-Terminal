"""Check restored SSH account choices without a worker or a live connection."""

from dataclasses import replace
import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from pint_terminal.models import Group, Host
from pint_terminal.session_layout import Placeholder
from pint_terminal.vault import Workspace


@pytest.fixture
def restored(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    group = Group("Lab", "first-user", "first-secret", "first.pem")
    a = Host(name="Core", group="Lab", address="core.example", inherit_credentials=True)
    b = Host(name="Core", group="Lab", address="core.example", username="second-user",
             password="second-secret", key_path="second.pem")
    workspace = Workspace(tmp_path / "example.pint", b"", b"", [a, b], {}, [group])
    starts, warnings, views = [], [], []
    main = SimpleNamespace(workspace=workspace,
                           open_terminal=lambda host, placeholder: starts.append(workspace.resolve_host(host)))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[1]))

    def restore(host):
        view = Placeholder(main, host.id)
        views.append(view)
        return view

    yield workspace, restore, starts, warnings
    for view in views:
        view.deleteLater()
    app.processEvents()


def test_same_device_restores_distinct_accounts_and_uses_the_current_password(restored):
    workspace, restore, starts, warnings = restored
    a, b = map(restore, workspace.hosts)
    assert not starts
    for view, user in ((a, "first-user"), (b, "second-user")):
        title = " ".join(w.text() for w in view.findChildren(QLabel))
        assert user in title and "secret" not in title and ".pem" not in title
    workspace.groups[0].password = "rotated"
    a.action.click()
    assert len(starts) == 1 and starts[0].password == "rotated" and not warnings
    assert json.dumps(workspace.settings) == "{}"


def test_indistinguishable_logins_require_vault_review(restored):
    workspace, restore, starts, warnings = restored
    a, b = workspace.hosts
    workspace.hosts[0] = replace(b, id=a.id, password="another", key_path="elsewhere.pem")
    assert all(restore(host).action.text() == "Open vault" for host in workspace.hosts)
    assert not starts and not warnings


@pytest.mark.parametrize("difference, usable", [
    ({"port": 2222}, True), ({"username": "third-user"}, True), ({"password": "another"}, False),
])
def test_login_added_later_only_blocks_a_restored_tab_it_cannot_be_told_from(restored, difference, usable):
    workspace, restore, starts, warnings = restored
    del workspace.hosts[0]
    saved = workspace.hosts[0]
    view = restore(saved)
    workspace.hosts.append(replace(saved, id="another", **difference))
    view.action.click()
    assert [host.password for host in starts] == ([saved.password] if usable else [])
    assert warnings == ([] if usable else ["Saved device changed"])


@pytest.mark.parametrize("change", ["group", "user", "source"])
def test_changed_account_cannot_start_from_stale_placeholder(restored, change):
    workspace, restore, starts, warnings = restored
    a, b = workspace.hosts
    if change == "group":
        view = restore(a)
        workspace.groups[0].username = "different"
    else:
        view = restore(b)
        if change == "user":
            b.username = "different"
        else:
            workspace.groups[0].username = b.username
            b.inherit_credentials = True
    view.action.click()
    assert warnings == ["Saved device changed"] and not starts
