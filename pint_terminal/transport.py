"""SSH, Telnet and serial sessions with cancellable reconnects."""
from __future__ import annotations

import asyncio
import codecs
from contextlib import closing
from ipaddress import ip_address
import os
import struct
import tempfile
import threading
from pathlib import Path

import asyncssh
import serial
import telnetlib3
from PySide6.QtCore import QThread, Signal

from .serial_ports import require_serial_port


class UnknownHostKey(Exception):
    def __init__(self, fingerprint: str, public_key: str):
        self.fingerprint, self.public_key = fingerprint, public_key
        self.key = public_key
        super().__init__(f"Unknown SSH host key: {fingerprint}")


class ChangedHostKey(Exception):
    """An existing host has presented a different SSH identity."""

    def __init__(self, message, *, fingerprint="", public_key="",
                 previous_fingerprints=(), host="", address="", port=22,
                 trust_snapshot=None):
        super().__init__(message)
        self.fingerprint = fingerprint
        self.public_key = public_key
        self.previous_fingerprints = tuple(previous_fingerprints)
        self.host, self.address, self.port = host, address, port
        self.trust_snapshot = trust_snapshot


_TRUST_LOCK = threading.RLock()


def _match_known_hosts(path, host, address, port):
    with _TRUST_LOCK:
        content = Path(path).read_text(encoding="utf-8") if Path(path).exists() else ""
    return _match_known_hosts_text(content, host, address, port)


def _match_known_hosts_text(content, host, address, port):
    known_hosts = asyncssh.import_known_hosts(content)
    port = None if port == 22 else port
    result = list(known_hosts.match(host, address, port))
    # A more specific trusted key must not hide an unported revocation.
    unported = known_hosts.match(host, address, None)
    for index in (2, 4, 6):
        result[index] = list(result[index]) + [item for item in unported[index] if item not in result[index]]
    # AsyncSSH's unported fallback can discard an entry containing only a
    # port-specific revocation. Match the qualified name directly, without
    # fallback, and retain revocations alongside any fallback trusted keys.
    # Its connection callback uses None to represent the standard SSH port.
    qualified_port = port or 22
    for name in {host, address} - {""}:
        specific = known_hosts.match(f"[{name}]:{qualified_port}", "", None)
        for index in (2, 4, 6):
            result[index] = list(result[index]) + [item for item in specific[index] if item not in result[index]]
    return tuple(result)


def _known_keys(path, host, address, port):
    return _match_known_hosts(path, host, address, port)[:3]


def trust_host_key(host, path: Path, exported_key: str):
    """Append a user-approved key. Never replace a previously trusted key."""
    with _TRUST_LOCK:
        _trust_host_key(host, path, exported_key)


def _trust_host_key(host, path: Path, exported_key: str):
    address, port = host.address, int(host.port)
    if any(c.isspace() for c in address) or any(c in address for c in ",[]*?|!/\x00"):
        raise ValueError("Invalid SSH host address")
    key = asyncssh.import_public_key(exported_key)
    # Approval is bound to the profile's hostname (or literal IP). No resolved
    # peer address is available here: passing a hostname as AsyncSSH's IP
    # argument makes its known-host matcher reject it before checking trust.
    try:
        ip_address(address)
    except ValueError:
        peer_address = ""
    else:
        peer_address = address
    existing, _, revoked = _known_keys(path, address, peer_address, port)
    if key in revoked or (existing and key not in existing):
        raise ChangedHostKey("SSH host key changed. Verify the device identity before changing trust.")
    if key in existing:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = address if port == 22 else f"[{address}]:{port}"
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as file:
        file.write(f"{name} {key.export_public_key().decode().strip()}\n")


def _replacement_contents(snapshot, host, address, port, key):
    """Prepare a narrow replacement without changing other endpoints' trust."""
    if not host or any(c.isspace() for c in host) or any(c in host for c in ",[]*?|!/\x00"):
        raise ValueError("Invalid SSH host address")
    content = snapshot.decode("utf-8")
    matched = _match_known_hosts_text(content, host, address, port)
    known, authorities, revoked = matched[:3]
    if key in revoked:
        raise ValueError("This SSH host key is revoked and cannot be approved.")
    if authorities or matched[3] or matched[5]:
        raise ValueError("This host uses certificate authority trust. Update that trust entry before reconnecting.")
    if not known or key in known:
        raise ValueError("SSH trust has changed. Connect again to verify the current host key.")
    name = host if port == 22 else f"[{host}]:{port}"
    lines = []
    for line in content.splitlines(keepends=True):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "@")):
            lines.append(line)
            continue
        pattern, data = stripped.split(None, 1)
        matched = _match_known_hosts_text(line, host, address, port)[0]
        if any(item in known for item in matched) and any(c in pattern for c in "*?|/!"):
            raise ValueError("This host uses a shared SSH trust pattern. Update that trust entry before reconnecting.")
        names = pattern.split(",")
        if name in names:
            remaining = [item for item in names if item != name]
            if remaining:
                lines.append(f"{','.join(remaining)} {data}\n")
        else:
            lines.append(line)
    updated = "".join(lines)
    if updated and not updated.endswith("\n"):
        updated += "\n"
    updated += f"{name} {key.export_public_key().decode().strip()}\n"
    new_known, new_authorities, new_revoked = _match_known_hosts_text(updated, host, address, port)[:3]
    if new_authorities or key in new_revoked or not new_known or any(item != key for item in new_known):
        raise ValueError("This host has additional SSH trust entries. Update those entries before reconnecting.")
    return updated.encode("utf-8")


def replace_host_key(host, path: Path, change: ChangedHostKey):
    """Replace only the exact observed identity after explicit user approval."""
    if not change.public_key or change.trust_snapshot is None:
        raise ValueError("This SSH host key cannot be replaced from this prompt.")
    if (host.address, int(host.port)) != (change.host, change.port):
        raise ValueError("The SSH destination has changed. Connect again before replacing its key.")
    key = asyncssh.import_public_key(change.public_key)
    if key.get_fingerprint() != change.fingerprint:
        raise ValueError("The SSH host key does not match the approved fingerprint.")
    path = Path(path)
    with _TRUST_LOCK:
        if not path.exists() or path.read_bytes() != change.trust_snapshot:
            raise ValueError("SSH trust has changed. Connect again before replacing its key.")
        updated = _replacement_contents(change.trust_snapshot, change.host,
                                        change.address, change.port, key)
        fd, temporary = tempfile.mkstemp(prefix=".known-hosts-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(updated)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


class _HostKeyClient(asyncssh.SSHClient):
    def __init__(self, path):
        self.path, self.problem = Path(path), None

    def validate_host_public_key(self, host, addr, port, key):
        key = key.convert_to_public()
        with _TRUST_LOCK:
            snapshot = self.path.read_bytes() if self.path.exists() else b""
        known, authorities, revoked = _match_known_hosts_text(snapshot.decode("utf-8"), host, addr, port)[:3]
        if key in revoked:
            self.problem = ChangedHostKey("This SSH host key is revoked. Connection blocked.")
        elif authorities:
            self.problem = ChangedHostKey("SSH host identity does not match its trusted authority. Connection blocked.")
        elif known:
            try:
                _replacement_contents(snapshot, host, addr, port, key)
            except ValueError as exc:
                self.problem = ChangedHostKey(str(exc))
            else:
                self.problem = ChangedHostKey(
                    "SSH host key changed. Verify the device identity before replacing its saved key.",
                    fingerprint=key.get_fingerprint(), public_key=key.export_public_key().decode(),
                    previous_fingerprints=tuple(dict.fromkeys(item.get_fingerprint() for item in known)),
                    host=host, address=addr, port=port, trust_snapshot=snapshot)
        else:
            self.problem = UnknownHostKey(key.get_fingerprint(), key.export_public_key().decode())
        return False


async def connect_ssh(host, known_hosts_path):
    path = Path(known_hosts_path)
    verifier = _HostKeyClient(path)
    kwargs = dict(host=host.address, port=int(host.port),
                  known_hosts=lambda name, address, port: _match_known_hosts(path, name, address, port),
                  client_factory=lambda: verifier, connect_timeout=15,
                  login_timeout=30, keepalive_interval=15, keepalive_count_max=3)
    if host.username:
        kwargs["username"] = host.username
    if host.password:
        kwargs["password"] = host.password
    if host.key_path:
        kwargs["client_keys"] = [str(Path(host.key_path).expanduser())]
    try:
        return await asyncssh.connect(**kwargs)
    except asyncssh.HostKeyNotVerifiable:
        if verifier.problem:
            raise verifier.problem from None
        raise


def error_text(exc):
    """Some errors, including connection timeouts, carry no message of their own."""
    return str(exc) or ("The connection timed out." if isinstance(exc, TimeoutError) else type(exc).__name__)


class _SerialWriter:
    """Bound input at the GUI boundary, with a fresh buffer for each port open."""

    _LIMIT = 1024 * 1024

    def __init__(self):
        self._lock = threading.Lock()
        self._buffer = bytearray()

    def write(self, text):
        with self._lock:
            if self._buffer is None:
                return
            space = self._LIMIT - len(self._buffer)
            if len(text) <= space:
                data = text.encode("utf-8")
                if len(data) <= space:
                    self._buffer.extend(data)
                    return
            # Never truncate a command and then append later keystrokes to it.
            self._buffer = None

    def take(self, size):
        with self._lock:
            if self._buffer is None:
                raise serial.SerialException("Serial input buffer full. Reconnect and paste smaller blocks.")
            chunk = self._buffer[:size]
            del self._buffer[:size]
            return chunk


class SessionWorker(QThread):
    output = Signal(str)
    status = Signal(str)
    error = Signal(str)
    host_key = Signal(str, str)
    changed_host_key = Signal(object)
    ended = Signal()

    def __init__(self, host, known_hosts_path: Path, parent=None):
        super().__init__(parent)
        self.host, self.known_hosts_path = host, Path(known_hosts_path)
        self._loop = self._task = self._writer = self._connection = None
        self._attempt = None
        self._stop = threading.Event()
        self._manual_reconnect = False
        self._restart_requested = False
        self._final_status = "Disconnected"
        self._cols, self._rows = 100, 30
        self.finished.connect(self._restart_after_finish)

    def _restart_after_finish(self):
        if self._restart_requested:
            self._restart_requested = False
            self._stop.clear()
            self.start()

    def run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._task = self._loop.create_task(self._run_sessions())
        try:
            self._loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        finally:
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self._loop.close()
            self._loop = self._writer = self._connection = None
            self.status.emit(self._final_status)
            self.ended.emit()

    async def _run_sessions(self):
        failures = 0
        while not self._stop.is_set():
            self._manual_reconnect = False
            self.status.emit("Connecting")
            started = asyncio.get_running_loop().time()
            try:
                self._attempt = asyncio.create_task(self._session())
                result = await self._attempt
                if result:
                    self._final_status = result
                    return
            except asyncio.CancelledError:
                if self._stop.is_set() or not self._manual_reconnect:
                    return
            except UnknownHostKey as exc:
                self._final_status = "Host key approval required"
                self.host_key.emit(exc.fingerprint, exc.public_key)
                return
            except ChangedHostKey as exc:
                if exc.public_key:
                    self._final_status = "Host key replacement approval required"
                    self.changed_host_key.emit(exc)
                else:
                    self._final_status = f"Connection failed: {exc}"
                    self.error.emit(str(exc))
                return
            except (asyncssh.HostKeyNotVerifiable, asyncssh.PermissionDenied,
                    asyncssh.KeyImportError, ValueError) as exc:
                self._final_status = f"Connection failed: {exc}"
                self.error.emit(str(exc))
                return
            except Exception as exc:
                self._final_status = f"Disconnected: {error_text(exc)}"
                self.error.emit(error_text(exc))
            finally:
                self._writer = None
                if self._connection:
                    self._connection.close()
                    try:
                        await self._connection.wait_closed()
                    except Exception:
                        pass
                    self._connection = None
            if self._stop.is_set():
                return
            if self._manual_reconnect:
                failures = 0
                continue
            # The OS can reassign a removed adapter's name to a different device.
            if self.host.protocol == "serial" or not self.host.auto_reconnect:
                return
            if asyncio.get_running_loop().time() - started > 60:
                failures = 0
            delay = min(30, 2 ** min(failures, 5))
            failures += 1
            self.status.emit(f"Reconnecting in {delay}s")
            try:
                self._attempt = asyncio.create_task(asyncio.sleep(delay))
                await self._attempt
            except asyncio.CancelledError:
                if not self._manual_reconnect or self._stop.is_set():
                    return

    async def _session(self):
        protocol = self.host.protocol.lower()
        if protocol == "serial":
            return await self._serial_session()
        if protocol == "ssh":
            self._connection = await connect_ssh(self.host, self.known_hosts_path)
            process = await self._connection.create_process(
                term_type="xterm-256color", term_size=(self._cols, self._rows),
                encoding="utf-8", errors="replace", stderr=asyncssh.STDOUT)
            self._writer = process.stdin
            self._process = process
            reader = process.stdout
        elif protocol == "telnet":
            reader, writer = await asyncio.wait_for(telnetlib3.open_connection(
                host=self.host.address, port=int(self.host.port), term="xterm-256color",
                cols=self._cols, rows=self._rows, encoding="utf8", encoding_errors="replace",
                connect_minwait=0.1, connect_maxwait=1.0), timeout=15)
            self._writer = self._connection = writer
            writer.set_ext_send_callback(telnetlib3.telopt.NAWS, lambda: (self._rows, self._cols))
        else:
            raise ValueError("Terminal connections support SSH, Telnet and serial")
        self.status.emit("Connected")
        self._final_status = "Disconnected"
        while not self._stop.is_set():
            data = await reader.read(65536)
            if not data:
                break
            self.output.emit(data)
        if protocol == "ssh":
            await asyncio.wait_for(process.wait_closed(), timeout=5)
            if process.exit_status is not None:
                return f"Session ended (exit {process.exit_status})"
            if self._connection.is_closed():
                return None
        return "Session ended"

    async def _serial_session(self):
        host = self.host
        device = require_serial_port(host.address)
        if self._stop.is_set():
            return
        try:
            port = serial.Serial(
                port=device, baudrate=host.baud_rate, bytesize=host.data_bits,
                parity=host.parity, stopbits=host.stop_bits, exclusive=True,
                rtscts=host.flow_control == "rtscts", xonxoff=host.flow_control == "xonxoff",
                timeout=0, write_timeout=0.5)
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"Cannot open {device}. Check the settings and close other apps using the port. {exc}"
            ) from exc

        with closing(port):
            if self._stop.is_set():
                return
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            self._writer = writer = _SerialWriter()
            self._final_status = "Disconnected"
            self.status.emit("Connected")
            # Interleave reads and writes even during a large paste at low baud.
            chunk_size = max(1, min(1024, host.baud_rate // 100))
            pending = b""
            try:
                while not self._stop.is_set():
                    data = port.read(65536)
                    if data:
                        text = decoder.decode(data)
                        if text:
                            self.output.emit(text)
                    if self._stop.is_set():
                        break
                    if not pending:
                        pending = writer.take(chunk_size)
                    idle = not data and not pending
                    if pending:
                        written = port.write(pending)
                        if not written:
                            raise serial.SerialTimeoutException("Serial write timed out.")
                        pending = pending[written:]
                    # An empty non-blocking serial read means idle, not EOF.
                    await asyncio.sleep(0.01 if idle else 0)
            finally:
                self._writer = None
                try:
                    port.reset_output_buffer()
                except Exception:
                    # The adapter may already be gone. Preserve the original error.
                    pass
                tail = decoder.decode(b"", final=True)
                if tail:
                    self.output.emit(tail)

    def _dispatch(self, callback):
        loop = self._loop
        if loop and loop.is_running():
            try:
                loop.call_soon_threadsafe(callback)
            except RuntimeError:
                pass

    def send(self, data: str):
        # Capture the current writer so keystrokes cannot cross reconnects.
        writer = self._writer
        if writer is None or self._stop.is_set():
            return
        if isinstance(writer, _SerialWriter):
            writer.write(data)
            return
        def write():
            if self._writer is writer and not self._stop.is_set():
                try:
                    writer.write(data)
                except (OSError, RuntimeError):
                    pass
        self._dispatch(write)

    def resize(self, cols: int, rows: int):
        self._cols, self._rows = max(1, min(cols, 65535)), max(1, min(rows, 65535))
        if self.host.protocol == "serial":
            return
        def update():
            if not self._writer:
                return
            if self.host.protocol.lower() == "ssh":
                self._process.change_terminal_size(self._cols, self._rows)
            elif self._writer.local_option.enabled(telnetlib3.telopt.NAWS):
                # telnetlib3 has no public resize helper; use its public IAC sender.
                size = struct.pack("!HH", self._cols, self._rows).replace(b"\xff", b"\xff\xff")
                self._writer.send_iac(b"\xff\xfa\x1f" + size + b"\xff\xf0")
        self._dispatch(update)

    def disconnect(self):
        self._restart_requested = False
        self._final_status = "Disconnected"
        self._stop.set()
        self._dispatch(lambda: self._task.cancel() if self._task else None)

    def reconnect(self):
        if not self.isRunning():
            self._restart_requested = False
            self._stop.clear()
            self.start()
            return
        # A previous Disconnect may still be releasing the port.
        if self._stop.is_set() or (self._task and self._task.done()):
            self._restart_requested = True
            return
        def retry():
            if self._task and self._task.done():
                self._restart_requested = True
                return
            self._manual_reconnect = True
            if self._attempt:
                self._attempt.cancel()
        self._dispatch(retry)
