"""Confirm an external connection request without adding a device to the vault."""

from ipaddress import ip_address

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QMessageBox, QSpinBox, QVBoxLayout,
)

from .dialogs import _key_row, _label, _password_row
from .icons import icon
from .models import DEFAULT_PORTS, Host, one_line
from .shell import label


class ConnectDialog(QDialog):
    def __init__(self, parent, workspace, request):
        super().__init__(parent)
        self.workspace = workspace
        self.request = request
        self._target = ip_address(request.address)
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
        self.address.setToolTip(request.address)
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
        for host in workspace.hosts:
            if self._matches(host):
                self.profile.addItem(f"{host.group} / {host.name}", host)
        form.addRow("Login" if ssh else "Device", self.profile)
        form.setRowVisible(self.profile, self.profile.count() > 1)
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

    def _matches(self, host):
        if host.protocol != self.request.protocol:
            return False
        try:
            # IPv6 equality includes the interface scope, even for equivalent spellings.
            return ip_address(host.address) == self._target
        except ValueError:
            return False  # Never resolve saved hostnames to find a login.

    def _select_profile(self):
        saved = self.profile.currentData()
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
        saved = self.profile.currentData()
        if saved and (saved not in self.workspace.hosts or not self._matches(saved) or saved.port != self.port.value()):
            QMessageBox.warning(self, self.windowTitle(), "The saved device changed. Reopen the connection.")
            return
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
