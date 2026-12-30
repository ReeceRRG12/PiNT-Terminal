"""Confirm an external connection request without adding a device to the vault."""

from collections import Counter
from dataclasses import dataclass, field
from ipaddress import ip_address

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QMessageBox, QSpinBox, QVBoxLayout,
)

from .dialogs import _key_row, _label, _password_row
from .icons import icon
from .models import DEFAULT_PORTS, Host, one_line
from .shell import label, literal


@dataclass(frozen=True)
class SavedChoice:
    """The reviewed identity, without copying a password or key path into the UI."""

    profile_id: str
    name: str
    group: str
    address: str
    port: int
    auto_reconnect: bool
    account: tuple[bool, str] | None
    title: str = field(compare=False)  # Similar logins change this one's label, not the device.


def _address(value):
    try:
        # IPv6 equality includes the interface scope, even for equivalent spellings.
        return ip_address(value)
    except ValueError:
        return value.casefold()  # Restored hostnames stay local. Desktop supplies only IPs.


def saved_choices(workspace, protocol, address):
    """Disambiguate matching profiles or leave an indistinguishable login to the vault."""
    target = _address(address)
    matches = [(host, f"{host.group} / {host.name}") for host in workspace.hosts
               if host.protocol == protocol and _address(host.address) == target]
    names = Counter(name for _, name in matches)
    choices = {}
    for host, name in matches:
        title, account = name, None
        if protocol == "ssh":
            source = workspace.find_group(host.group) if host.inherit_credentials else host
            if source is None:
                choices[host.id] = None
                continue
            account = host.inherit_credentials, source.username
            if names[name] > 1:
                origin = "Group" if host.inherit_credentials else "Custom"
                user = one_line(source.username) or "Computer login"
                title = f"{user} · {origin} · Port {host.port} · {name}"
        choices[host.id] = SavedChoice(host.id, host.name, host.group, host.address, host.port,
                                      host.auto_reconnect, account, title)
    if protocol == "ssh":
        titles = Counter(choice.title for choice in choices.values() if choice)
        for key, choice in choices.items():
            if choice and titles[choice.title] > 1:
                choices[key] = None
    return choices


class ConnectDialog(QDialog):
    def __init__(self, parent, workspace, request):
        super().__init__(parent)
        self.workspace = workspace
        self.request = request
        self._host = None
        ssh = request.protocol == "ssh"
        protocol = "SSH" if ssh else "Telnet"
        self.setWindowTitle(f"{protocol} quick connect")
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(16)

        header = QHBoxLayout()
        header.setSpacing(12)
        mark = label("", "emblem")
        mark.setFixedSize(44, 44)
        mark.setAlignment(Qt.AlignCenter)
        mark.setPixmap(icon("terminal", "accent", 24).pixmap(24, 24))
        header.addWidget(mark)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("QUICK CONNECT", "eyebrow"))
        titles.addWidget(label(f"{protocol} session", "detailTitle"))
        header.addLayout(titles, 1)
        layout.addLayout(header)

        form = self.form = QFormLayout()
        form.setSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        self.address = QLineEdit(request.address)
        self.address.setReadOnly(True)
        self.address.setToolTip(literal(request.address))
        self.address.setCursorPosition(0)
        form.addRow("Address", self.address)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setFixedWidth(110)
        self.port.setAlignment(Qt.AlignCenter)
        self.port.setValue(DEFAULT_PORTS[request.protocol])
        form.addRow("Port", self.port)

        self.profile = QComboBox()
        self.profile.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.profile.addItem("Manual login" if ssh else "One-off session")
        choices = saved_choices(workspace, request.protocol, request.address)
        for choice in choices.values():
            if choice:
                self.profile.addItem(choice.title, choice)
                self.profile.setItemData(self.profile.count() - 1, literal(choice.title), Qt.ToolTipRole)
        form.addRow("Login" if ssh else "Device", self.profile)
        form.setRowVisible(self.profile, self.profile.count() > 1)
        if None in choices.values():
            form.addRow(_label("Some saved logins cannot be distinguished. Give the devices "
                               "different names in the vault to use them here.", "muted"))
        self.login_rows = ()
        if ssh:
            self.username = QLineEdit()
            self.username.setPlaceholderText("Defaults to your computer login")
            password_row = _password_row(self, "")
            self.password.setPlaceholderText("Optional for key authentication")
            key_row = _key_row(self, "")
            form.addRow("Username", self.username)
            form.addRow("Password", password_row)
            form.addRow("SSH key file", key_row)
            self.login_rows = (self.username, password_row, key_row)
        self.profile.currentIndexChanged.connect(self._select_profile)
        layout.addWidget(_label(
            "Check the address before connecting. New logins are not saved." if ssh else
            "Telnet is unencrypted. Sign in at the terminal prompt.", "muted"))

        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.connect_button = self.buttons.addButton("Connect", QDialogButtonBox.AcceptRole)
        self.connect_button.setObjectName("primary")
        self.connect_button.setAutoDefault(False)
        self.buttons.accepted.connect(self._connect)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        if self.profile.count() > 1:
            self.profile.setFocus()
        elif ssh:
            self.username.setFocus()
        else:
            self.port.setFocus()

    def keyPressEvent(self, event):
        # QDialogButtonBox can make the first accept button the default on
        # show. Return in a login field must never approve a connection.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not self.connect_button.hasFocus():
            event.accept()
            return
        super().keyPressEvent(event)

    def _select_profile(self):
        saved = self.profile.currentData()
        self.profile.setToolTip(literal(saved.title) if saved else "")
        if self.port.isEnabled():
            self._manual_port = self.port.value()
        self.port.setValue(saved.port if saved else self._manual_port)
        self.port.setEnabled(saved is None)
        for row in self.login_rows:
            self.form.setRowVisible(row, saved is None)
        if self.login_rows:
            self.password_toggle.setChecked(False)
        self.adjustSize()

    def choose_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select SSH private key")
        if path:
            self.key.setText(path)

    def _connect(self):
        saved = None
        choice = self.profile.currentData()
        if choice:
            current = saved_choices(self.workspace, self.request.protocol, self.request.address)
            if current.get(choice.profile_id) != choice or choice.port != self.port.value():
                QMessageBox.warning(self, self.windowTitle(), "The saved device changed. Reopen the connection.")
                return
            saved = next(host for host in self.workspace.hosts if host.id == choice.profile_id)
        # Known hosts can pin the exact spelling of a saved IPv6 address.
        host = Host(name=saved.name if saved else self.request.address,
                    address=saved.address if saved else self.request.address,
                    protocol=self.request.protocol, port=self.port.value(),
                    auto_reconnect=saved.auto_reconnect if saved else False)
        try:
            if host.protocol == "ssh":
                if saved:
                    login = self.workspace.resolve_host(saved)
                    host.username, host.password, host.key_path = login.username, login.password, login.key_path
                else:
                    host.username = self.username.text().strip()
                    host.password = one_line(self.password.text())
                    host.key_path = self.key.text().strip()
            self._host = host.validate()
        except ValueError as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))
            return
        self.accept()

    def host(self):
        return self._host
