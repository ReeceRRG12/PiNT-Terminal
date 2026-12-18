"""Serial discovery and portable profiles, without touching any physical ports."""

from dataclasses import replace

import pytest
from serial.tools.list_ports_common import ListPortInfo

from pint_terminal import serial_ports
from pint_terminal.models import Group, Host
from pint_terminal.serial_profiles import BUILTIN_PROFILES, custom_profiles, delete_profile, save_profile
from pint_terminal.vault import Workspace


def test_serial_discovery_is_explicit_and_rechecked(monkeypatch):
    ports = [ListPortInfo(device, skip_link_detection=True)
             for device in ("COM12", "COM2", "/dev/cu.KeySerial1")]
    ports[0].description = "USB Serial Port"
    ports[2].description = "Keyspan"
    monkeypatch.setattr(serial_ports.list_ports, "comports", lambda: ports)
    assert serial_ports.list_serial_ports() == [
        ("/dev/cu.KeySerial1", "Keyspan"), ("COM2", ""), ("COM12", "USB Serial Port")]
    assert serial_ports.require_serial_port("com12") == "COM12"
    assert serial_ports.require_serial_port("/dev/cu.KeySerial1") == "/dev/cu.KeySerial1"
    ports.pop()
    for missing in ("/dev/cu.KeySerial1", "COM1", "socket://localhost:23", "/tmp/file"):
        with pytest.raises(ValueError, match="unavailable"):
            serial_ports.require_serial_port(missing)


def test_serial_discovery_error_is_actionable(monkeypatch):
    def unavailable():
        raise OSError("Permission denied")

    monkeypatch.setattr(serial_ports.list_ports, "comports", unavailable)
    with pytest.raises(ValueError, match="refresh.*Permission denied"):
        serial_ports.list_serial_ports()


@pytest.mark.parametrize("changes", [
    {"address": "COM0"}, {"address": "COM1/other"}, {"address": "socket://localhost:23"},
    {"address": "/tmp/file"}, {"address": "/dev/cu.foo/../bar"}, {"address": "/dev/cu.foo\n"},
    {"port": 22}, {"username": "admin"}, {"password": "hidden"}, {"key_path": "id_rsa"},
    {"inherit_credentials": True}, {"baud_rate": True}, {"baud_rate": 0}, {"baud_rate": 4_000_001},
    {"data_bits": 9}, {"stop_bits": True}, {"stop_bits": 1.5}, {"parity": "X"},
    {"flow_control": "unknown"}, {"flow_control": []}, {"auto_reconnect": "true"},
])
def test_serial_profile_rejects_invalid_settings(changes):
    host = Host(name="Switch", protocol="serial", address="COM7")
    with pytest.raises(ValueError):
        Host.from_dict({**host.to_dict(), **changes})


def test_mixed_vault_round_trip_preserves_network_profiles_and_isolates_serial(tmp_path):
    password = "serial profile test passphrase"
    workspace = Workspace.create(tmp_path / "vault.pint", password)
    workspace.groups = [Group(name="Lab", username="admin", password="group-secret", key_path="id_rsa")]
    ssh = Host(name="Core", group="Lab", address="192.0.2.1", inherit_credentials=True)
    assert set(ssh.to_dict()) == {
        "id", "name", "address", "protocol", "port", "username", "password", "key_path",
        "group", "tags", "auto_reconnect", "inherit_credentials"}
    assert Host.from_dict(ssh.to_dict()) == ssh
    console = Host(name="Core console", group="Lab", protocol="serial", address="/dev/cu.KeySerial1",
                   baud_rate=115200, data_bits=7, parity="E", stop_bits=2, flow_control="rtscts")
    workspace.hosts = [ssh, console, replace(console, id="second-port", address="COM12")]
    bundle = workspace.export_bundle(tmp_path / "vault.pintbundle")
    assert b"KeySerial1" not in workspace.path.read_bytes()
    restored = Workspace.import_bundle(bundle, tmp_path / "restored.pint", password)
    assert restored.hosts == workspace.hosts
    network, mac, windows = (restored.resolve_host(host) for host in restored.hosts)
    assert network.password == "group-secret" and network.auto_reconnect
    for profile in (mac, windows):
        assert not profile.auto_reconnect and profile.port is None
        assert (profile.username, profile.password, profile.key_path) == ("", "", "")
        assert profile.serial_format == "7E2"


def test_custom_profiles_are_encrypted_portable_and_do_not_change_saved_devices(tmp_path):
    password = "serial profile test passphrase"
    workspace = Workspace.create(tmp_path / "vault.pint", password)
    workspace.settings["known_hosts"] = "preserve"
    settings = dict(baud_rate=57600, data_bits=7, parity="O", stop_bits=2, flow_control="xonxoff")
    save_profile(workspace, "  Rack console  ", settings)
    assert b"Rack console" not in workspace.path.read_bytes()
    assert not workspace.hosts and not workspace.groups
    assert custom_profiles(Workspace.open(workspace.path, password)) == {"Rack console": settings}
    host = Host(name="Lab", protocol="serial", address="COM9", **custom_profiles(workspace)["Rack console"])
    workspace.hosts.append(host)
    with pytest.raises(ValueError, match="already exists"):
        save_profile(workspace, "rack console", settings)
    changed = dict(settings, baud_rate=38400)
    save_profile(workspace, "Rack console", changed, replace=True)
    bundle = workspace.export_bundle(tmp_path / "portable.pintbundle")
    restored = Workspace.import_bundle(bundle, tmp_path / "other.pint", password)
    assert custom_profiles(restored) == {"Rack console": changed}
    delete_profile(restored, "Rack console")
    reopened = Workspace.open(restored.path, password)
    assert not custom_profiles(reopened)
    assert reopened.settings["known_hosts"] == "preserve"
    assert reopened.hosts[0].baud_rate == 57600


def test_custom_profile_validation_and_save_rollback(tmp_path, monkeypatch):
    workspace = Workspace.create(tmp_path / "vault.pint", "serial profile test passphrase")
    settings = BUILTIN_PROFILES["115200 8N1"]
    for name in (*BUILTIN_PROFILES, "Manual", "  ", "bad\nname"):
        with pytest.raises(ValueError):
            save_profile(workspace, name.upper(), settings, replace=True)
        with pytest.raises(ValueError):
            delete_profile(workspace, name)
    for invalid in (dict(settings, address="COM8"), dict(settings, baud_rate=-1), {"password": "secret"}):
        with pytest.raises(ValueError):
            save_profile(workspace, "USB", invalid)
    assert not custom_profiles(workspace)
    save_profile(workspace, "USB", settings)

    def failed_save():
        raise OSError("Disk full")

    monkeypatch.setattr(workspace, "save", failed_save)
    with pytest.raises(ValueError, match="Disk full"):
        save_profile(workspace, "USB", dict(settings, baud_rate=9600), replace=True)
    with pytest.raises(ValueError, match="Disk full"):
        delete_profile(workspace, "USB")
    assert custom_profiles(workspace) == {"USB": settings}
