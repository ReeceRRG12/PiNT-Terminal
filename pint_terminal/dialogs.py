"""Device and group forms for the encrypted connection vault."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
    QSpinBox, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from .icons import set_icon
from .models import (
    DEFAULT_PORTS, SERIAL_BAUD_RATES, SERIAL_FLOW_CONTROL, SERIAL_PARITY,
    Group, Host, one_line, validate_serial_settings,
)
from .serial_ports import list_serial_ports
from .serial_profiles import BUILTIN_PROFILES, custom_profiles, delete_profile, save_profile


def _label(text, kind=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(True)
    if kind:
        widget.setObjectName(kind)
    return widget


def _key_row(owner, path):
    owner.key = QLineEdit(path)
    owner.key.setPlaceholderText("Optional private key file")
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(owner.key, 1)
    owner.key_browse = QPushButton("Browse")
    owner.key_browse.clicked.connect(owner.choose_key)
    layout.addWidget(owner.key_browse)
    return row


def _password_row(owner, password):
    owner.password = QLineEdit(password)
    owner.password.setEchoMode(QLineEdit.Password)
    owner.password.setPlaceholderText("Saved in the encrypted workspace")
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(owner.password, 1)
    owner.password_toggle = QPushButton("Show")
    owner.password_toggle.setCheckable(True)
    owner.password_toggle.setAutoDefault(False)
    owner.password_toggle.setAccessibleName("Show password")

    def toggle_password(visible):
        owner.password.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password)
        owner.password_toggle.setText("Hide" if visible else "Show")
        owner.password_toggle.setAccessibleName("Hide password" if visible else "Show password")

    owner.password_toggle.toggled.connect(toggle_password)
    owner.finished.connect(lambda *_: owner.password_toggle.setChecked(False))
    layout.addWidget(owner.password_toggle)
    return row


class _PortDelegate(QStyledItemDelegate):
    """Show the adapter name in the list, leaving only the device in the editor."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        description = index.data(Qt.UserRole)
        if description and description != option.text:
            option.text += f"  ·  {description}"


def _editable_choice():
    choice = QComboBox()
    choice.setEditable(True)
    choice.setInsertPolicy(QComboBox.NoInsert)
    # A typed COM1 must never turn into COM10 on focus loss.
    choice.setCompleter(None)
    return choice


def _choice(options, selected):
    choice = QComboBox()
    for value, label in options.items():
        choice.addItem(label, value)
    choice.setCurrentIndex(choice.findData(selected))
    return choice


class _SerialDialog(QDialog):
    """Shared serial controls. Profiles copy settings and never select a port."""

    def _add_serial_rows(self, form, workspace, host=None):
        self.workspace = workspace
        self.serial_rows = []
        if host and host.protocol != "serial":
            warning = _label(
                "Saving as Serial replaces this device's network address and removes any custom credentials. "
                "Add a separate device to keep both connections.", "muted")
            form.addRow(warning)
            self.serial_rows.append(warning)
        port_row = QWidget()
        layout = QHBoxLayout(port_row)
        layout.setContentsMargins(0, 0, 0, 0)
        self.serial_port = _editable_choice()
        self.serial_port.setItemDelegate(_PortDelegate(self.serial_port))
        self.serial_port.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.serial_port.setAccessibleName("Serial port")
        self.serial_port.lineEdit().setPlaceholderText("Select or type a port")
        if host and host.protocol == "serial":
            self.serial_port.setEditText(host.address)
        layout.addWidget(self.serial_port, 1)
        self.refresh_ports = QPushButton("Refresh")
        self.refresh_ports.setAutoDefault(False)
        self.refresh_ports.clicked.connect(self.refresh_serial_ports)
        layout.addWidget(self.refresh_ports)
        form.addRow("Serial port", port_row)
        self.port_note = _label("", "muted")
        form.addRow(self.port_note)
        self.serial_port.currentTextChanged.connect(self.update_port_note)

        profile_row = QWidget()
        actions = QHBoxLayout(profile_row)
        actions.setContentsMargins(0, 0, 0, 0)
        self.profile = QComboBox()
        self.profile.setAccessibleName("Serial profile")
        self.profile.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        actions.addWidget(self.profile, 1)
        self.save_profile_button = QPushButton("Save as…")
        self.save_profile_button.setAccessibleName("Save serial profile")
        self.save_profile_button.setToolTip("Save these settings as a profile, without the port")
        self.remove_profile_button = QPushButton()
        set_icon(self.remove_profile_button, "delete")
        self.remove_profile_button.setAccessibleName("Remove serial profile")
        self.remove_profile_button.setToolTip("Remove the selected custom profile")
        for button in (self.save_profile_button, self.remove_profile_button):
            button.setAutoDefault(False)
            actions.addWidget(button)
            if workspace is None:
                button.hide()
        self.save_profile_button.clicked.connect(self._save_profile)
        self.remove_profile_button.clicked.connect(self._remove_profile)
        form.addRow("Profile", profile_row)
        self.profile_error = None
        self._load_profiles()
        if self.profile_error:
            notice = _label(self.profile_error, "muted")
            form.addRow(notice)
            self.serial_rows.append(notice)
        self.profile.currentIndexChanged.connect(self._apply_profile)

        settings = host or Host()
        self.baud_rate = _editable_choice()
        self.baud_rate.addItems([str(rate) for rate in SERIAL_BAUD_RATES])
        rate = str(settings.baud_rate)
        self.baud_rate.setCurrentIndex(self.baud_rate.findText(rate))
        self.baud_rate.setEditText(rate)
        self.data_bits = _choice({n: str(n) for n in (5, 6, 7, 8)}, settings.data_bits)
        self.parity = _choice(SERIAL_PARITY, settings.parity)
        self.stop_bits = _choice({1: "1", 2: "2"}, settings.stop_bits)
        self.flow_control = _choice(SERIAL_FLOW_CONTROL, settings.flow_control)
        rows = [
            ("Baud rate", self.baud_rate), ("Data bits", self.data_bits),
            ("Parity", self.parity), ("Stop bits", self.stop_bits),
            ("Flow control", self.flow_control),
        ]
        self.serial_rows.extend((port_row, self.port_note, profile_row))
        for title, field in rows:
            form.addRow(title, field)
            self.serial_rows.append(field)
            field.currentTextChanged.connect(self._mark_manual)

    def _serial_settings(self):
        rate = self.baud_rate.currentText().strip()
        if not rate.isascii() or not rate.isdecimal():
            raise ValueError("Enter a whole number for the baud rate.")
        return dict(baud_rate=int(rate), data_bits=self.data_bits.currentData(),
                    parity=self.parity.currentData(), stop_bits=self.stop_bits.currentData(),
                    flow_control=self.flow_control.currentData())

    def _load_profiles(self, selected=None):
        try:
            self.custom = custom_profiles(self.workspace)
        except ValueError as exc:
            # Invalid saved profiles must not block device editing or manual access.
            self.custom = {}
            self.save_profile_button.setEnabled(False)
            self.save_profile_button.setToolTip(str(exc))
            self.profile_error = "Saved profiles could not be read. Manual and built-in settings are available."
        self.profiles = {**BUILTIN_PROFILES, **self.custom}
        with QSignalBlocker(self.profile):
            self.profile.clear()
            self.profile.addItem("Manual")
            for name in self.profiles:
                self.profile.addItem(name, name)
                self.profile.setItemData(self.profile.count() - 1, escape(name), Qt.ToolTipRole)
            if selected:
                self.profile.setCurrentIndex(self.profile.findData(selected))
        self.profile.setToolTip(escape(selected or "Manual"))
        self.remove_profile_button.setEnabled(selected in self.custom)

    def _apply_profile(self):
        name = self.profile.currentData()
        self.profile.setToolTip(escape(name or "Manual"))
        self.remove_profile_button.setEnabled(name in self.custom)
        if not name:
            return
        settings = self.profiles[name]
        rate = str(settings["baud_rate"])
        with QSignalBlocker(self.baud_rate):
            self.baud_rate.setCurrentIndex(self.baud_rate.findText(rate))
            self.baud_rate.setEditText(rate)
        for key in ("data_bits", "parity", "stop_bits", "flow_control"):
            choice = getattr(self, key)
            with QSignalBlocker(choice):
                choice.setCurrentIndex(choice.findData(settings[key]))

    def _mark_manual(self):
        self.profile.setCurrentIndex(0)

    def _save_profile(self):
        try:
            settings = self._serial_settings()
            validate_serial_settings(**settings)
            name, accepted = QInputDialog.getText(
                self, "Save serial profile", "Name for these settings (port excluded)")
            if not accepted:
                return
            name = name.strip()
            existing = next((key for key in self.custom if key.casefold() == name.casefold()), None)
            if existing:
                answer = QMessageBox.question(
                    self, "Replace serial profile", f"Replace <b>{escape(existing)}</b> with these settings?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    return
                name = existing
            save_profile(self.workspace, name, settings, replace=bool(existing))
            self._load_profiles(name)
        except ValueError as exc:
            QMessageBox.warning(self, "Save serial profile", str(exc))

    def _remove_profile(self):
        name = self.profile.currentData()
        if name not in self.custom:
            return
        if QMessageBox.question(
            self, "Remove serial profile", f"Remove <b>{escape(name)}</b>? Saved devices keep their settings.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        try:
            delete_profile(self.workspace, name)
            self._load_profiles()
        except ValueError as exc:
            QMessageBox.warning(self, "Remove serial profile", str(exc))

    def _port_name(self):
        device = self.serial_port.currentText().strip()
        return device.upper() if device.lower().startswith("com") else device

    def refresh_serial_ports(self):
        current = self._port_name()
        error = None
        try:
            ports = list_serial_ports()
        except ValueError as exc:
            ports, error = [], str(exc)
        # Preserve even an absent or partially typed device across rescans.
        with QSignalBlocker(self.serial_port):
            self.serial_port.clear()
            for device, description in ports:
                self.serial_port.addItem(device, description)
            self.serial_port.setCurrentIndex(self.serial_port.findText(current))
            self.serial_port.setEditText(current)
        if error:
            self.port_note.setText(error)
        else:
            self.update_port_note()

    def update_port_note(self):
        device = self._port_name()
        index = self.serial_port.findText(device)
        if index >= 0:
            note = self.serial_port.itemData(index) or "Serial port detected."
        elif device:
            note = "Port not detected. Check the adapter and choose Refresh."
        elif self.serial_port.count():
            note = "Choose the console port for your device."
        else:
            note = "No ports detected. Connect an adapter, check its driver and choose Refresh."
        self.port_note.setText(note)


class SerialQuickConnectDialog(_SerialDialog):
    def __init__(self, parent=None, *, workspace):
        super().__init__(parent)
        self.result_host = None
        self.setWindowTitle("Serial quick connect")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(14)
        layout.addWidget(_label(self.windowTitle(), "section"))
        form = QFormLayout()
        form.setSpacing(10)
        self._add_serial_rows(form, workspace)
        layout.addLayout(form)
        layout.addWidget(_label(
            "Profiles save the line settings. Choose the local port each time.", "muted"))
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.connect_button = buttons.addButton("Connect", QDialogButtonBox.AcceptRole)
        self.connect_button.setObjectName("primary")
        self.connect_button.setDefault(True)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh_serial_ports()
        self.resize(600, self.sizeHint().height())

    def save(self):
        try:
            address = self._port_name()
            if not address:
                raise ValueError("Select a serial port to connect.")
            # A port may have vanished since the dialog was opened.
            self.refresh_serial_ports()
            if self.serial_port.findText(address) < 0:
                raise ValueError(self.port_note.text())
            profile = self.profile.currentData()
            name = f"{profile} · {address}" if profile else address
            self.result_host = Host(name=name, protocol="serial", address=address,
                                    **self._serial_settings()).validate()
            self.accept()
        except ValueError as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))


class HostDialog(_SerialDialog):
    def __init__(self, parent=None, host=None, groups=None, selected_group=None, *, workspace=None):
        super().__init__(parent)
        self.host = host
        self.available_groups = list(groups or [])
        self.result_host = None
        self.setWindowTitle("Edit device" if host else "New device")
        self.setMinimumWidth(520)
        self.resize(580, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(14)
        layout.addWidget(_label(self.windowTitle(), "section"))

        # Keep Save and Cancel visible on smaller screens and at larger scaling.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        fields = QVBoxLayout(content)
        fields.setContentsMargins(0, 0, 8, 0)
        fields.setSpacing(14)
        form = QFormLayout()
        form.setSpacing(10)
        self.name = QLineEdit(host.name if host else "")
        self.name.setPlaceholderText("Device name")
        self.protocol = QComboBox()
        self.protocol.addItems(["SSH", "Telnet", "Serial", "SFTP", "FTP"])
        if host:
            self.protocol.setCurrentIndex(self.protocol.findText(host.protocol, Qt.MatchFixedString))
        network = host if host and host.protocol != "serial" else None
        self.address = QLineEdit(network.address if network else "")
        self.address.setPlaceholderText("Hostname or IP address")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self._network_protocol = network.protocol if network else "ssh"
        self.port.setValue(network.port if network else DEFAULT_PORTS["ssh"])

        self.group = QComboBox()
        names = sorted({group.name for group in self.available_groups}, key=str.casefold)
        current_group = host.group if host else selected_group
        if current_group and current_group not in names:
            names.append(current_group)
        self.group.addItems(names or ["Ungrouped"])
        if current_group:
            self.group.setCurrentText(current_group)

        self.credential_source = QComboBox()
        self.credential_source.addItems(["Use group credentials", "Custom credentials"])
        inherit = host.inherit_credentials if host else bool(self.available_groups)
        self.credential_source.setCurrentIndex(0 if inherit else 1)
        self.username = QLineEdit(host.username if host else "")
        password_row = _password_row(self, host.password if host else "")
        key_row = _key_row(self, host.key_path if host else "")
        self.tags = QLineEdit(host.tags if host else "")
        self.tags.setPlaceholderText("Optional, for example: switch, core")
        for title, field in [
            ("Group", self.group), ("Name", self.name), ("Protocol", self.protocol),
            ("Address", self.address), ("Port", self.port),
        ]:
            form.addRow(title, field)
        self._add_serial_rows(form, workspace, host)
        form.addRow("Credentials", self.credential_source)
        self.credential_note = _label("", "muted")
        form.addRow(self.credential_note)
        for title, field in [
            ("Username", self.username), ("Password", password_row),
            ("SSH key file", key_row), ("Tags", self.tags),
        ]:
            form.addRow(title, field)
        self.credential_form = form
        self.custom_credential_rows = (self.username, password_row, key_row)
        fields.addLayout(form)
        self.reconnect = QCheckBox("Reconnect after an interrupted connection")
        self.reconnect.setChecked(network.auto_reconnect if network else True)
        fields.addWidget(self.reconnect)
        self.network_note = _label(
            "Telnet login is interactive; saved credentials are not sent automatically. "
            "Telnet and FTP use unencrypted network connections.\n"
            "SSH key files stay on this computer and are not included in workspace exports.", "muted")
        fields.addWidget(self.network_note)
        self.serial_note = _label(
            "Sign in and reconnect manually. PiNT sends no saved credentials.", "muted")
        fields.addWidget(self.serial_note)
        fields.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setObjectName("primary")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.credential_source.currentIndexChanged.connect(self.update_credentials)
        self.group.currentTextChanged.connect(self.update_credentials)
        self.protocol.currentTextChanged.connect(self.update_protocol)
        self.update_protocol()

    def update_protocol(self):
        protocol = self.protocol.currentText().lower()
        serial = protocol == "serial"
        self.credential_form.setSpacing(8 if serial else 10)
        for field in self.serial_rows:
            self.credential_form.setRowVisible(field, serial)
        for field in (self.address, self.port, self.credential_source, self.credential_note):
            self.credential_form.setRowVisible(field, not serial)
        self.reconnect.setVisible(not serial)
        self.network_note.setVisible(not serial)
        self.serial_note.setVisible(serial)
        if serial:
            self.refresh_serial_ports()
        elif self._network_protocol != protocol:
            self.port.setValue(DEFAULT_PORTS[protocol])
            self._network_protocol = protocol
        self.update_credentials()

    def update_credentials(self, *_):
        inherited = self.credential_source.currentIndex() == 0
        serial = self.protocol.currentText() == "Serial"
        self.password_toggle.setChecked(False)
        for field in (self.username, self.password, self.password_toggle, self.key, self.key_browse):
            field.setEnabled(not inherited and not serial)
        for field in self.custom_credential_rows:
            self.credential_form.setRowVisible(field, not inherited and not serial)
        if serial:
            return
        if inherited:
            group_name = self.group.currentText()
            group = next((item for item in self.available_groups if item.name == group_name), None)
            username = group.username if group and group.username else "No default username"
            self.credential_note.setText(
                f"Using the full credential set from {group_name}.\n"
                f"Username: {username}. New sessions and file operations use these defaults. "
                "Existing sessions keep their credentials.\n"
                "To view the saved group password, open Edit group.")
        else:
            self.credential_note.setText(
                "These credentials apply only to this device. Blank fields stay blank; "
                "group credentials are not added.")

    def choose_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select SSH private key")
        if path:
            self.key.setText(path)

    def save(self):
        try:
            protocol = self.protocol.currentText().lower()
            serial = protocol == "serial"
            address = self._port_name() if serial else self.address.text().strip()
            values = dict(
                name=self.name.text().strip() or address, address=address, protocol=protocol,
                group=self.group.currentText(), tags=self.tags.text().strip(),
            )
            if serial:
                if not address:
                    raise ValueError("Select or type a serial port.")
                values.update(self._serial_settings())
            else:
                values.update(
                    port=self.port.value(), username=self.username.text().strip(),
                    password=one_line(self.password.text()), key_path=self.key.text().strip(),
                    auto_reconnect=self.reconnect.isChecked(),
                    inherit_credentials=self.credential_source.currentIndex() == 0,
                )
            if self.host:
                values["id"] = self.host.id
            self.result_host = Host(**values).validate()
            self.accept()
        except ValueError as exc:
            QMessageBox.warning(self, "Device details", str(exc))


class GroupDialog(QDialog):
    def __init__(self, parent=None, group=None, groups=None, device_count=0):
        super().__init__(parent)
        self.original_group = group
        self.available_groups = list(groups or [])
        self.result_group = None
        self.setWindowTitle("Edit group" if group else "New group")
        self.setMinimumWidth(520)
        self.resize(580, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(14)
        layout.addWidget(_label(self.windowTitle(), "section"))
        layout.addWidget(_label(
            "Set the standard credentials for network devices in this group. "
            "Each can use these defaults or its own custom credentials.", "muted"))
        form = QFormLayout()
        form.setSpacing(10)
        self.name = QLineEdit(group.name if group else "")
        self.name.setPlaceholderText("For example: Home lab")
        self.username = QLineEdit(group.username if group else "")
        password_row = _password_row(self, group.password if group else "")
        key_row = _key_row(self, group.key_path if group else "")
        for title, field in [
            ("Group name", self.name), ("Username", self.username),
            ("Password", password_row), ("SSH key file", key_row),
        ]:
            form.addRow(title, field)
        for field in (self.name, self.username, self.password, self.key):
            field.setMinimumHeight(42)
        layout.addLayout(form)
        note = (f"This group contains {device_count} {'device' if device_count == 1 else 'devices'}. " if group else "")
        layout.addWidget(_label(
            note + "New sessions and file operations use these defaults. "
            "Existing sessions keep their credentials. "
            "Devices using custom credentials keep their own settings.\n"
            "Telnet and serial logins remain interactive. SSH key files are not included in workspace exports.", "muted"))
        layout.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setObjectName("primary")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def choose_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select SSH private key")
        if path:
            self.key.setText(path)

    def save(self):
        try:
            name = self.name.text().strip()
            if not self.original_group or name != self.original_group.name:
                for group in self.available_groups:
                    if self.original_group and group.name == self.original_group.name:
                        continue
                    if group.name.casefold() == name.casefold():
                        raise ValueError("A group with this name already exists. Choose another name.")
            self.result_group = Group(
                name=name, username=self.username.text().strip(),
                password=one_line(self.password.text()), key_path=self.key.text().strip(),
            ).validate()
            self.accept()
        except ValueError as exc:
            QMessageBox.warning(self, "Group details", str(exc))
