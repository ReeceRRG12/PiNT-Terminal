"""Serial device setup with synthetic macOS and Windows adapter lists."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMessageBox

from pint_terminal import dialogs
from pint_terminal.models import Group, Host


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def form(qt_app, monkeypatch):
    # Never enumerate real hardware. An unexpected warning should fail the test.
    monkeypatch.setattr(dialogs, "list_serial_ports", lambda: [])
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: pytest.fail(text))
    opened = []

    def create(quick=False, **kwargs):
        dialog = (dialogs.SerialQuickConnectDialog if quick else dialogs.HostDialog)(**kwargs)
        opened.append(dialog)
        dialog.show()
        qt_app.processEvents()
        return dialog

    yield create
    for dialog in opened:
        dialog.reject()
        dialog.deleteLater()
    qt_app.processEvents()


def test_serial_choice_scans_on_demand_and_saves_only_the_device(form, monkeypatch):
    scans = []

    def scan():
        scans.append(True)
        return [("COM3", "USB serial converter"), ("COM11", "Keyspan USB Serial Port")]

    monkeypatch.setattr(dialogs, "list_serial_ports", scan)
    dialog = form(groups=[Group(name="Lab", username="admin", password="secret")])
    assert not scans and not dialog.serial_port.isVisible()
    dialog.protocol.setCurrentText("Serial")
    assert len(scans) == 1
    assert dialog.serial_port.isVisible() and dialog.serial_port.currentText() == ""
    assert dialog.refresh_ports.isVisible()
    for field in (dialog.address, dialog.port, dialog.reconnect, dialog.credential_source,
                  dialog.credential_note, dialog.username, dialog.password, dialog.key):
        assert not field.isVisible()
    dialog.serial_port.setCurrentIndex(1)
    assert "Keyspan" in dialog.port_note.text()
    dialog.save()
    assert dialog.result() == QDialog.Accepted
    host = dialog.result_host
    assert host.name == host.address == "COM11"
    assert host.group == "Lab" and host.protocol == "serial" and host.port is None
    assert not host.inherit_credentials and not host.auto_reconnect
    assert host.username == host.password == host.key_path == ""
    assert (host.baud_rate, host.data_bits, host.parity, host.stop_bits, host.flow_control) == (
        9600, 8, "N", 1, "none")


def test_edit_disconnected_port_refresh_and_change_settings(form, monkeypatch):
    port = "/dev/cu.KeySerial1"
    devices = [("/dev/cu.usbserial-02", "Other adapter")]
    monkeypatch.setattr(dialogs, "list_serial_ports", lambda: devices)
    original = Host(name="Rack console", address=port, protocol="serial", auto_reconnect=False,
                    baud_rate=115200, data_bits=7, parity="E", stop_bits=2, flow_control="rtscts")
    dialog = form(host=original)
    assert dialog.serial_port.currentText() == port
    assert "not detected" in dialog.port_note.text()
    assert dialog.baud_rate.currentText() == "115200"
    assert dialog.data_bits.currentText() == "7"
    assert dialog.parity.currentData() == "E"
    assert dialog.stop_bits.currentText() == "2"
    assert dialog.flow_control.currentData() == "rtscts"
    devices.append((port, "Keyspan"))
    dialog.refresh_ports.click()
    assert dialog.serial_port.currentText() == port
    assert "Keyspan" in dialog.port_note.text()
    devices.pop()
    dialog.refresh_ports.click()
    assert dialog.serial_port.currentText() == port
    dialog.baud_rate.setEditText("250000")
    dialog.data_bits.setCurrentText("8")
    dialog.parity.setCurrentIndex(dialog.parity.findData("O"))
    dialog.stop_bits.setCurrentText("1")
    dialog.flow_control.setCurrentIndex(dialog.flow_control.findData("xonxoff"))
    dialog.save()
    saved = dialog.result_host
    assert saved.id == original.id and saved.address == port and saved.name == "Rack console"
    assert (saved.baud_rate, saved.data_bits, saved.parity, saved.stop_bits, saved.flow_control) == (
        250000, 8, "O", 1, "xonxoff")
    assert original.baud_rate == 115200


def test_missing_port_and_invalid_baud_require_correction(form, monkeypatch):
    notices = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: notices.append(text))
    dialog = form()
    dialog.protocol.setCurrentText("Serial")
    assert "No ports" in dialog.port_note.text()
    dialog.save()
    assert dialog.result_host is None and "serial port" in notices[-1]
    dialog.serial_port.setEditText("COM1")
    monkeypatch.setattr(dialogs, "list_serial_ports", lambda: [("COM10", "USB console")])
    dialog.refresh_ports.click()
    assert dialog.serial_port.currentText() == "COM1"
    dialog.baud_rate.setEditText("115k")
    dialog.save()
    assert dialog.result_host is None and "baud rate" in notices[-1]
    dialog.baud_rate.setEditText("115200")
    dialog.save()
    assert dialog.result_host.address == "COM1" and dialog.result_host.baud_rate == 115200


def test_scan_failure_keeps_saved_device_and_allows_retry(form, monkeypatch):
    def failure():
        raise ValueError("Could not list ports")

    monkeypatch.setattr(dialogs, "list_serial_ports", failure)
    original = Host(name="Lab", protocol="serial", address="COM5", auto_reconnect=False)
    dialog = form(host=original)
    assert dialog.serial_port.currentText() == "COM5"
    assert "Could not list ports" in dialog.port_note.text()
    monkeypatch.setattr(dialogs, "list_serial_ports", lambda: [("COM5", "USB console")])
    dialog.refresh_ports.click()
    assert dialog.port_note.text() == "USB console"
    monkeypatch.setattr(dialogs, "list_serial_ports", failure)
    dialog.refresh_ports.click()
    assert dialog.serial_port.count() == 0 and dialog.serial_port.currentText() == "COM5"
    dialog.save()
    assert dialog.result_host == original


def test_com_names_use_canonical_case_but_macos_paths_keep_their_case(form, monkeypatch):
    monkeypatch.setattr(dialogs, "list_serial_ports", lambda: [
        ("COM7", "USB console"), ("/dev/cu.KeySerial1", "Keyspan")])
    dialog = form()
    dialog.protocol.setCurrentText("Serial")
    dialog.serial_port.setEditText("/dev/cu.keyserial1")
    dialog.refresh_ports.click()
    assert dialog.serial_port.currentText() == "/dev/cu.keyserial1"
    assert "not detected" in dialog.port_note.text()
    dialog.serial_port.setEditText("com7")
    assert dialog.port_note.text() == "USB console"
    dialog.refresh_ports.click()
    assert dialog.serial_port.currentText() == "COM7"
    dialog.serial_port.setEditText("Com7")
    dialog.save()
    assert dialog.result_host.address == "COM7"


def test_protocol_switch_separates_serial_and_network_fields(form):
    original = Host(name="Switch", address="192.0.2.1", port=2222, username="user",
                    password="secret", key_path="key", group="Lab")
    dialog = form(host=original, groups=[Group(name="Lab"), Group(name="Office")])
    dialog.password_toggle.click()
    dialog.protocol.setCurrentText("Serial")
    warning = next(label for label in dialog.findChildren(QLabel) if "Saving as Serial" in label.text())
    assert warning.isVisible() and "Add a separate device" in warning.text()
    assert dialog.password.echoMode() == QLineEdit.Password
    dialog.group.setCurrentText("Office")
    assert not dialog.password.isVisible()
    assert not dialog.serial_port.currentText()
    dialog.serial_port.setEditText("COM4")
    dialog.protocol.setCurrentText("SSH")
    assert not warning.isVisible()
    assert dialog.address.text() == original.address and dialog.port.value() == 2222
    assert dialog.password.isVisible() and dialog.password.text() == original.password
    assert not dialog.baud_rate.isVisible()
    dialog.protocol.setCurrentText("Serial")
    dialog.save()
    saved = dialog.result_host
    assert saved.address == "COM4" and saved.group == "Office"
    assert saved.username == saved.password == saved.key_path == ""
    assert not saved.inherit_credentials
    assert original.password == "secret"


def test_quick_connect_requires_current_port_and_copies_profile(form, monkeypatch):
    devices = [("COM12", "USB console")]
    notices = []
    monkeypatch.setattr(dialogs, "list_serial_ports", lambda: devices)
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: notices.append(text))
    workspace = SimpleNamespace(settings={})
    dialog = form(quick=True, workspace=workspace)
    dialog.profile.setCurrentText("115200 8N1")
    assert not dialog.serial_port.currentText() and dialog.baud_rate.currentText() == "115200"
    assert not dialog.remove_profile_button.isEnabled()
    dialog.connect_button.click()
    assert "serial port" in notices[-1] and dialog.result_host is None
    dialog.serial_port.setCurrentIndex(0)
    devices[:] = [("COM13", "Replacement adapter")]
    dialog.connect_button.click()
    assert "not detected" in notices[-1] and dialog.result_host is None
    assert dialog.serial_port.currentText() == "COM12"
    dialog.serial_port.setCurrentIndex(0)
    dialog.connect_button.click()
    saved = dialog.result_host
    assert dialog.result() == QDialog.Accepted
    assert saved.name == "115200 8N1 · COM13" and saved.address == "COM13"
    assert saved.baud_rate == 115200 and saved.serial_format == "8N1"
    assert saved.protocol == "serial" and not saved.auto_reconnect and workspace.settings == {}


def test_quick_manual_line_edit_clears_profile_but_keeps_port(form, monkeypatch):
    monkeypatch.setattr(dialogs, "list_serial_ports", lambda: [("/dev/cu.KeySerial1", "USB console")])
    dialog = form(quick=True, workspace=SimpleNamespace(settings={}))
    dialog.serial_port.setCurrentIndex(0)
    dialog.profile.setCurrentText("115200 8N1")
    dialog.parity.setCurrentText("Even")
    assert dialog.profile.currentText() == "Manual"
    assert dialog.baud_rate.currentText() == "115200"
    dialog.profile.setCurrentText("Ruckus ICX 7150 USB-C")
    assert dialog.baud_rate.currentText() == "9600" and dialog.parity.currentData() == "N"
    dialog.baud_rate.setEditText("250000")
    assert dialog.profile.currentText() == "Manual"
    dialog.save()
    assert dialog.result_host.name == dialog.result_host.address == "/dev/cu.KeySerial1"
    assert dialog.result_host.baud_rate == 250000


def test_profiles_save_without_port_and_require_approval_for_replace_and_remove(form, monkeypatch):
    workspace = SimpleNamespace(settings={}, save=lambda: None)
    monkeypatch.setattr(dialogs.QInputDialog, "getText", lambda *_: ("Lab console", True))
    dialog = form(quick=True, workspace=workspace)
    dialog.baud_rate.setEditText("57600")
    dialog.flow_control.setCurrentText("RTS/CTS")
    dialog.save_profile_button.click()
    assert dialog.profile.currentText() == "Lab console"
    assert not dialog.serial_port.currentText()
    assert dialogs.custom_profiles(workspace)["Lab console"] == dict(
        baud_rate=57600, data_bits=8, parity="N", stop_bits=1, flow_control="rtscts")
    dialog.baud_rate.setEditText("38400")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    dialog.save_profile_button.click()
    assert dialogs.custom_profiles(workspace)["Lab console"]["baud_rate"] == 57600
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    dialog.save_profile_button.click()
    assert dialogs.custom_profiles(workspace)["Lab console"]["baud_rate"] == 38400
    dialog.reject()
    host = Host(protocol="serial", name="Bench", address="COM2", baud_rate=19200)
    device = form(host=host, workspace=workspace)
    assert device.profile.currentText() == "Manual" and device.baud_rate.currentText() == "19200"
    device.profile.setCurrentText("Lab console")
    assert device.serial_port.currentText() == "COM2" and device.remove_profile_button.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    device.remove_profile_button.click()
    assert device.profile.currentText() == "Lab console"
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    device.remove_profile_button.click()
    assert not dialogs.custom_profiles(workspace) and device.profile.currentText() == "Manual"
    device.save()
    assert device.result_host.baud_rate == 38400 and device.result_host.flow_control == "rtscts"
    assert device.result_host.id == host.id and host.baud_rate == 19200


def test_profile_cannot_overwrite_builtins_or_report_a_failed_save_as_success(form, monkeypatch):
    def broken_save():
        raise OSError("Disk full")

    notices = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: notices.append(text))
    workspace = SimpleNamespace(settings={}, save=broken_save)
    dialog = form(workspace=workspace)
    dialog.protocol.setCurrentText("Serial")
    monkeypatch.setattr(dialogs.QInputDialog, "getText", lambda *_: ("115200 8n1", True))
    dialog.save_profile_button.click()
    assert "built in" in notices[-1] and workspace.settings == {}
    monkeypatch.setattr(dialogs.QInputDialog, "getText", lambda *_: ("My profile", True))
    dialog.save_profile_button.click()
    assert "Disk full" in notices[-1] and workspace.settings == {}
    assert dialog.profile.currentText() == "Manual" and dialog.profile.findText("My profile") == -1


def test_unreadable_profiles_leave_manual_and_network_forms_usable(form, monkeypatch):
    workspace = SimpleNamespace(settings={"serial_profiles": {"Invalid": {}}})
    monkeypatch.setattr(dialogs, "list_serial_ports", lambda: [("COM4", "USB console")])
    device = form(workspace=workspace)
    notice = next(label for label in device.findChildren(QLabel) if "could not be read" in label.text())
    assert not notice.isVisible()
    device.protocol.setCurrentText("Serial")
    assert notice.isVisible() and not device.save_profile_button.isEnabled()
    device.protocol.setCurrentText("SSH")
    device.address.setText("192.0.2.2")
    device.save()
    assert device.result_host.address == "192.0.2.2"
    quick = form(quick=True, workspace=workspace)
    assert not quick.save_profile_button.isEnabled()
    quick.serial_port.setCurrentIndex(0)
    quick.profile.setCurrentText("115200 8N1")
    quick.save()
    assert quick.result_host.address == "COM4" and quick.result_host.baud_rate == 115200
