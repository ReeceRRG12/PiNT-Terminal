"""Portable connection profiles, independent of the user interface."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
import re
from typing import Any
from uuid import uuid4


DEFAULT_PORTS = {"ssh": 22, "telnet": 23, "sftp": 22, "ftp": 21}
SERIAL_BAUD_RATES = (300, 600, 1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600)
SERIAL_PARITY = {"N": "None", "E": "Even", "O": "Odd"}
SERIAL_FLOW_CONTROL = {"none": "None", "rtscts": "RTS/CTS", "xonxoff": "XON/XOFF"}
SERIAL_FIELDS = {"baud_rate", "data_bits", "parity", "stop_bits", "flow_control"}


def one_line(text: str) -> str:
    """Drop a line break that was pasted unseen into a hidden password field."""
    return "".join(text.splitlines())


def validate_serial_settings(*, baud_rate, data_bits, parity, stop_bits, flow_control) -> None:
    if type(baud_rate) is not int or not 1 <= baud_rate <= 4_000_000:
        raise ValueError("Enter a baud rate between 1 and 4,000,000.")
    if type(data_bits) is not int or data_bits not in (5, 6, 7, 8):
        raise ValueError("Choose 5, 6, 7 or 8 data bits.")
    if type(stop_bits) is not int or stop_bits not in (1, 2):
        raise ValueError("Choose 1 or 2 stop bits.")
    if not isinstance(parity, str) or parity not in SERIAL_PARITY:
        raise ValueError("Choose none, even or odd parity.")
    if not isinstance(flow_control, str) or flow_control not in SERIAL_FLOW_CONTROL:
        raise ValueError("Choose no flow control, RTS/CTS or XON/XOFF.")


@dataclass
class Group:
    name: str
    username: str = ""
    password: str = field(default="", repr=False)
    key_path: str = ""

    def validate(self) -> Group:
        for name in ("name", "username", "password", "key_path"):
            value = getattr(self, name)
            if not isinstance(value, str) or "\x00" in value:
                raise ValueError(f"Group {name} must be text without null characters.")
        if not self.name.strip():
            raise ValueError("A group needs a name.")
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Group:
        if not isinstance(value, dict):
            raise ValueError("A group must be an object.")
        if set(value) - {item.name for item in fields(cls)}:
            raise ValueError("The group contains unsupported fields.")
        try:
            return cls(**value).validate()
        except TypeError as exc:
            raise ValueError("The group is invalid.") from exc


@dataclass
class Host:
    id: str = field(default_factory=lambda: str(uuid4()))
    name: str = ""
    address: str = ""
    protocol: str = "ssh"
    port: int | None = None
    username: str = ""
    password: str = field(default="", repr=False)
    key_path: str = ""
    group: str = "Ungrouped"
    tags: str = ""
    auto_reconnect: bool = True
    inherit_credentials: bool = False
    baud_rate: int = 9600
    data_bits: int = 8
    parity: str = "N"
    stop_bits: int = 1
    flow_control: str = "none"

    def __post_init__(self) -> None:
        if self.protocol == "serial" and self.auto_reconnect is True:
            # The OS can assign the same port to a different adapter after removal.
            self.auto_reconnect = False
        if self.protocol != "serial" and self.port is None:
            self.port = DEFAULT_PORTS.get(self.protocol, 22)

    @property
    def serial_format(self) -> str:
        return f"{self.data_bits}{self.parity}{self.stop_bits}"

    def _validate_serial(self) -> None:
        if self.port is not None or self.auto_reconnect:
            raise ValueError("Serial devices use a local port and manual reconnect.")
        if self.inherit_credentials or self.username or self.password or self.key_path:
            raise ValueError("Serial login is interactive. Remove saved credentials.")
        if not self.address.isprintable() or not re.fullmatch(
                r"(?i:COM)[1-9][0-9]*|/dev/(?:cu\.|tty)[^/]+", self.address):
            raise ValueError("Choose a local serial port such as COM3 or /dev/cu.usbserial.")
        validate_serial_settings(**{key: getattr(self, key) for key in SERIAL_FIELDS})

    def validate(self) -> Host:
        for name in ("id", "name", "address", "protocol", "username", "password", "key_path", "group", "tags"):
            value = getattr(self, name)
            if not isinstance(value, str) or "\x00" in value:
                raise ValueError(f"Host {name} must be text without null characters.")
        if not self.id or not self.name.strip() or not self.address.strip():
            raise ValueError("A host needs an ID, a name and an address.")
        if not isinstance(self.auto_reconnect, bool):
            raise ValueError("Automatic reconnect must be a boolean.")
        if not isinstance(self.inherit_credentials, bool):
            raise ValueError("Group credential inheritance must be a boolean.")
        if self.protocol == "serial":
            self._validate_serial()
            return self
        if self.protocol not in DEFAULT_PORTS:
            raise ValueError("Choose SSH, Telnet, Serial, SFTP or FTP.")
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 1 <= self.port <= 65535:
            raise ValueError("The port must be between 1 and 65535.")
        if any(character.isspace() for character in self.address):
            raise ValueError("Use a hostname or IP address without spaces.")
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        data = asdict(self)
        # Keep workspaces without serial profiles readable by previous versions.
        if self.protocol != "serial":
            for key in SERIAL_FIELDS:
                del data[key]
        return data

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Host:
        if not isinstance(value, dict):
            raise ValueError("A host must be an object.")
        known = {item.name for item in fields(cls)}
        if value.get("protocol") != "serial":
            known -= SERIAL_FIELDS
        if set(value) - known:
            raise ValueError("The host contains unsupported fields.")
        try:
            return cls(**value).validate()
        except TypeError as exc:
            raise ValueError("The host profile is invalid.") from exc
