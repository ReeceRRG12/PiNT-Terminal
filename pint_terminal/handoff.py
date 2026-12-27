"""A local, one-request handoff between copies of PiNT Terminal."""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time

from PySide6.QtCore import QDir, QLockFile, QStandardPaths, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from . import __version__


@dataclass(frozen=True)
class ConnectRequest:
    protocol: str
    address: str

    def __post_init__(self):
        if self.protocol not in ("ssh", "telnet") or len(self.address) > 110:
            raise ValueError("Expected SSH or Telnet and one IP address.")
        literal, separator, zone = self.address.partition("%")
        address = ipaddress.ip_address(literal)
        if separator and (address.version != 6 or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", zone)):
            raise ValueError("Invalid IPv6 scope.")

    def encode(self):
        return f"{self.protocol} {self.address}\n".encode("ascii")

    @classmethod
    def decode(cls, data):
        if len(data) > 128 or not data.endswith(b"\n"):
            raise ValueError("Invalid request.")
        protocol, address = data[:-1].decode("ascii").split(" ")
        return cls(protocol, address)


def register_executable(settings):
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        settings.setValue("executable", str(Path(sys.executable).absolute()))
        settings.setValue("version", __version__)
        settings.sync()


def _directory():
    if sys.platform == "win32":
        root = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "connect"
        root.mkdir(parents=True, exist_ok=True)
    else:
        # macOS ignores socket access bits. Keep the socket itself inside a
        # private directory and refuse pre-existing links or foreign owners.
        root = Path(QDir.tempPath()) / f"pint-{os.getuid()}"
        root.mkdir(mode=0o700, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError("The Terminal connection directory is not private.")
    return root


def _endpoint(marker):
    if sys.platform == "win32":
        return "PiNT-Terminal-" + marker.stem
    return str(marker.with_suffix(""))


def _forward(marker, request):
    owner = QLockFile(str(marker))
    owner.setStaleLockTime(0)
    if owner.tryLock(0):
        # The previous owner crashed or closed during discovery.
        QLocalServer.removeServer(_endpoint(marker))
        owner.unlock()
        return False
    client = QLocalSocket()
    client.setReadBufferSize(1)
    client.connectToServer(_endpoint(marker))
    if not client.waitForConnected(1000):
        raise OSError("The running copy of PiNT Terminal is unavailable.")
    if sys.platform == "win32":
        import ctypes
        # Pass foreground permission to the listening process, not the
        # PyInstaller bootloader which started it.
        pid, *_ = owner.getLockInfo()
        if 0 < pid < 0xffffffff:
            ctypes.windll.user32.AllowSetForegroundWindow(pid)
    client.write(request.encode())
    client.flush()
    if not client.bytesAvailable():
        client.waitForReadyRead(3000)
    if bytes(client.read(1)) != b"+":
        raise OSError("The running copy of PiNT Terminal did not confirm the request.")
    return True


class Handoff(QLocalServer):
    received = Signal(object)

    def __init__(self):
        super().__init__()
        self.setSocketOptions(QLocalServer.UserAccessOption)
        self.newConnection.connect(self._accept)
        self._owner = None
        self._clients = set()

    def start(self, request):
        """Return True only when an existing window took the request."""
        root = _directory()
        # Serialise discovery and listen, including two simultaneous cold opens.
        startup = QLockFile(str(root / "startup.lock"))
        if not startup.tryLock(5000):
            raise OSError("PiNT Terminal is still starting. Please try again.")
        try:
            if request:
                for marker in sorted(root.glob("*.receiver")):
                    if _forward(marker, request):
                        return True
            # Each normal launch keeps its own workspace and listener. Closing
            # the oldest copy leaves the next one immediately discoverable.
            marker = root / f"{time.time_ns():x}-{secrets.token_hex(6)}.receiver"
            self._owner = QLockFile(str(marker))
            self._owner.setStaleLockTime(0)
            if not self._owner.tryLock(0) or not self.listen(_endpoint(marker)):
                self.close()
                raise OSError("Cannot listen for local connection requests.")
            return False
        finally:
            startup.unlock()

    def close(self):
        super().close()
        if self._owner:
            self._owner.unlock()
            self._owner = None
        for client in list(self._clients):
            client.abort()

    def _accept(self):
        while self.hasPendingConnections():
            client = self.nextPendingConnection()
            client.disconnected.connect(client.deleteLater)
            if len(self._clients) >= 8:
                client.abort()
                continue
            self._clients.add(client)
            client.disconnected.connect(lambda c=client: self._clients.discard(c))
            client.setReadBufferSize(129)
            timer = QTimer(client)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda c=client: c.abort())
            timer.start(2000)
            client.readyRead.connect(lambda c=client: self._read(c))
            self._read(client)

    def _read(self, client):
        if client.bytesAvailable() > 128:
            client.abort()
            return
        if not client.canReadLine():
            return
        try:
            request = ConnectRequest.decode(bytes(client.readAll()))
        except ValueError:
            client.abort()
            return
        client.write(b"+")
        client.disconnectFromServer()
        self.received.emit(request)
