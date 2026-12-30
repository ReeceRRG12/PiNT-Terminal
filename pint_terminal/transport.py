"""SSH, Telnet and serial sessions with cancellable reconnects."""
from __future__ import annotations

import asyncio
import codecs
from concurrent.futures import Future
from contextlib import closing, suppress
from functools import partial
from ipaddress import ip_address
import os
import select
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

import asyncssh
import serial
import telnetlib3
from asyncssh.public_key import get_public_key_algs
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


class LoginRefused(ConnectionError):
    """The device dropped the login, or opened no terminal after it. Trying again would repeat the password."""


_TRUST_LOCK = threading.RLock()


class TrustedKeys:
    """Approved host keys for an open workspace, in known_hosts format.

    They are held in memory because macOS clears old files from the temp
    folder, even while an app still needs them.
    """

    def __init__(self, text=""):
        self._data = text.encode("utf-8")

    def exists(self):
        return True

    def read_bytes(self):
        return self._data

    def read_text(self, encoding="utf-8"):
        return self._data.decode(encoding)

    def write_bytes(self, data):
        self._data = bytes(data)


def _trust_source(value):
    return value if isinstance(value, TrustedKeys) else Path(value)


def _write_trust(target, data):
    if isinstance(target, TrustedKeys):
        target.write_bytes(data)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".known-hosts-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _match_known_hosts(path, host, address, port):
    path = _trust_source(path)
    with _TRUST_LOCK:
        content = path.read_text(encoding="utf-8") if path.exists() else ""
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
    path = _trust_source(path)
    name = address if port == 22 else f"[{address}]:{port}"
    content = path.read_bytes() if path.exists() else b""
    if content and not content.endswith(b"\n"):
        content += b"\n"
    _write_trust(path, content + f"{name} {key.export_public_key().decode().strip()}\n".encode("utf-8"))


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
        remaining = [item for item in names if item.lower() != name.lower()]
        if len(remaining) < len(names):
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
    # AsyncSSH gives the name in lower case. Save it as typed, since versions up to 0.7.2 match the case.
    if (host.address.lower(), int(host.port)) != (change.host.lower(), change.port):
        raise ValueError("The SSH destination has changed. Connect again before replacing its key.")
    key = asyncssh.import_public_key(change.public_key)
    if key.get_fingerprint() != change.fingerprint:
        raise ValueError("The SSH host key does not match the approved fingerprint.")
    path = _trust_source(path)
    with _TRUST_LOCK:
        if not path.exists() or path.read_bytes() != change.trust_snapshot:
            raise ValueError("SSH trust has changed. Connect again before replacing its key.")
        _write_trust(path, _replacement_contents(change.trust_snapshot, host.address,
                                                 change.address, change.port, key))


# Total time spent waiting on the agent for one login, including any unlock prompt.
_AGENT_SECONDS = 20


class _Agent:
    """Keep one agent connection on its own thread. Windows agent calls can block that thread."""
    _frozen = None  # Avoid starting more threads while a timed-out system call is still blocked.

    def __init__(self, agent, *, wanted):
        self._agent, self.wanted, self.silent = agent, wanted, False
        self._remaining = _AGENT_SECONDS
        self._binding = None
        self._thread = None
        self._ready, self._done = Future(), Future()
        self._stop = asyncio.Event()
        self._closing = False
        # AsyncSSH's key pairs call sign() on the original client, even after a key is copied.
        if hasattr(agent, "sign"):
            agent.sign = partial(self._request, agent.sign)

    def _run(self):
        # Pageant's shared memory belongs to the thread that opened it. Keep all
        # operations, including closing the pipe or socket, on this same loop.
        try:
            with asyncio.Runner() as runner:
                self._ready.set_result(runner.get_loop())
                runner.run(self._stop.wait())
                self._agent.close()
                runner.run(self._agent.wait_closed())
        except OSError:
            # The socket may have disappeared during shutdown.
            pass
        finally:
            if not self._ready.done():
                self._ready.set_result(None)
            self._done.set_result(None)

    async def _request(self, method, *args):
        if not self.wanted or self._closing:
            raise ValueError("The SSH agent is not in use.")
        if not self._thread and _Agent._frozen and _Agent._frozen.is_alive():
            self.silent = True
        if self.silent:
            raise ValueError("The SSH agent did not answer.")
        if not self._thread:
            self._thread = threading.Thread(target=self._run, name="pint-ssh-agent", daemon=True)
            self._thread.start()
        started = time.monotonic()
        try:
            async with asyncio.timeout(self._remaining):
                loop = await asyncio.shield(asyncio.wrap_future(self._ready))
                if not loop or self._closing:
                    raise ValueError("The SSH agent is unavailable.")
                request = asyncio.run_coroutine_threadsafe(method(*args), loop)
                return await asyncio.wrap_future(request)
        except asyncio.CancelledError:
            # A disconnect can cancel the login before AsyncSSH calls close().
            _Agent._frozen = self._thread
            self.close()
            raise
        except TimeoutError:
            self.silent = True
            _Agent._frozen = self._thread
            self.close()
            raise ValueError("The SSH agent did not answer.") from None
        finally:
            self._remaining -= time.monotonic() - started

    async def bind_session(self, *args):
        if self.wanted:
            await self._request(self._agent.bind_session, *args)
        else:
            # Keep the binding for fallback without delaying a chosen key.
            self._binding = args

    async def get_keys(self, identities=None):
        if self.wanted and self._binding:
            args, self._binding = self._binding, None
            with suppress(ValueError):  # Like AsyncSSH, allow agents without the bind extension.
                await self.bind_session(*args)
        return await self._request(self._agent.get_keys, identities)

    def close(self):
        if self._closing:
            return
        self._closing = True
        if self._thread:
            def stop(ready):
                if loop := ready.result():
                    loop.call_soon_threadsafe(self._stop.set)
            self._ready.add_done_callback(stop)
        else:
            self._agent.close()

    async def wait_closed(self):
        if not self._thread:
            await self._agent.wait_closed()
        elif self._closing and not self.silent:
            # Cancelling a login can leave a synchronous Windows request in flight.
            try:
                await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(self._done)), 0.5)
            except TimeoutError:
                _Agent._frozen = self._thread


class _HostKeyClient(asyncssh.SSHClient):
    def __init__(self, path, *, password="", agent_last=False, use_agent=True):
        self.path, self.problem = _trust_source(path), None
        self.connection = self.agent = None
        self.agent_last, self.use_agent = agent_last, use_agent
        self.password, self.password_sent, self.password_refused = password, False, False
        self.still_offered = set()

    def connection_made(self, conn):
        self.connection = conn
        # AsyncSSH asks for saved types of host key only, so a replaced device with none of them would
        # look faulty. Asking for the rest last lets its new key be shown, and still needs approval.
        saved = conn._server_host_key_algs
        conn._server_host_key_algs = [*saved, *(name for name in get_public_key_algs() if name not in saved)]
        if conn._agent:
            self.agent = conn._agent = _Agent(conn._agent, wanted=self.use_agent)
        choose = conn._choose_signature_alg

        def choose_signature(pair):
            # Older devices do not say which signatures they take, and may know only SHA-1.
            # AsyncSSH would try SHA-2 alone, and such a device would refuse the key.
            if not conn._server_sig_algs and b"ssh-rsa" in pair.sig_algorithms:
                pair.set_sig_algorithm(b"ssh-rsa")
                return True
            return choose(pair)
        conn._choose_signature_alg = choose_signature

    def connection_lost(self, exc):
        if self.connection:
            # AsyncSSH does not give the reason to a terminal that is still opening.
            self.connection.set_extra_info(lost=exc)

    def login_started(self):
        # AsyncSSH sets this key only after the host key has been accepted.
        return self.connection is not None and self.connection.get_server_host_key() is not None

    def send_password(self):
        self.password_sent = True
        return self.password

    # AsyncSSH asks for another password, in each way the device takes, once the saved one is refused.
    def password_auth_requested(self):
        self._ask_again("password")

    def kbdint_auth_requested(self):
        self._ask_again("keyboard-interactive")
        return NotImplemented

    def _ask_again(self, kind):
        self.password_refused = self.password_sent
        if self.password_sent:
            self.still_offered.add(kind)

    async def public_key_auth_requested(self):
        """Offer the SSH agent's keys once the device has refused the chosen one."""
        if not self.agent_last or not self.agent:
            return None
        self.agent_last, self.agent.wanted = False, True
        try:
            return await self.agent.get_keys()
        except ValueError:
            return None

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


_ANSWER_SECONDS, _LOGIN_SECONDS = 15, 60
# AsyncSSH's own reasons. A device can end the connection with the same error and its own text.
_HUNG_UP = "Connection lost"
_LOGIN_TIMED_OUT = "Login timeout expired"
_LINK_LOST = "Server not responding to keepalive"
# Hashes of the logins where a device refused the saved password but took a key.
_KEY_LOGINS = set()
# Hashes of the logins to send as a plain password first, because the device refused keyboard-interactive.
_PLAIN_LOGINS = set()


def _send_another_way(login, plain_first):
    """Start the next connection with the kind of password login that this one did not start with."""
    if plain_first:
        _PLAIN_LOGINS.discard(login)
    else:
        _PLAIN_LOGINS.add(login)


async def connect_ssh(host, known_hosts):
    trust = _trust_source(known_hosts)
    # AsyncSSH offers every agent key before the chosen one, which can use up the device's login attempts.
    verifier = _HostKeyClient(trust, password=host.password, use_agent=not host.key_path,
                              agent_last=bool(host.key_path and not host.password))
    login = hash((host.address, int(host.port), host.username, host.password))
    plain_first = login in _PLAIN_LOGINS
    # The saved device holds every setting. An alias in ~/.ssh/config would
    # change the address after its host key had been approved.
    kwargs = dict(host=host.address, port=int(host.port), config=None,
                  known_hosts=lambda name, address, port: _match_known_hosts(trust, name, address, port),
                  client_factory=lambda: verifier, login_timeout=_LOGIN_SECONDS,
                  keepalive_interval=15, keepalive_count_max=3,
                  # Some older devices offer only these, which AsyncSSH leaves out. This adds them last.
                  kex_algs="+diffie-hellman-group-exchange-sha1,diffie-hellman-group1-sha1",
                  encryption_algs="+aes256-cbc,aes192-cbc,aes128-cbc,3des-cbc",
                  server_host_key_algs="+ssh-rsa,ssh-dss", pubkey_signature_algs="+ssh-rsa",
                  # Without this, a certificate file in ~/.ssh stops every connection.
                  x509_trusted_certs=None)
    if host.username:
        kwargs["username"] = host.username
    if host.password:
        kwargs["password"] = verifier.send_password
        # A few devices offer both of these but accept only one. A refused password goes the
        # other way on the next connection, as trying both now would count as two failed logins.
        kinds = ["keyboard-interactive", "password"]
        if plain_first:
            kinds.reverse()
        # Every default key offered first uses up one of the device's login attempts.
        kinds.insert(0 if host.key_path or login in _KEY_LOGINS else 2, "publickey")
        kwargs["preferred_auth"] = kinds
    if host.key_path:
        kwargs["client_keys"] = [str(Path(host.key_path).expanduser())]
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(None) as limit:
            # A device can answer at once but take far longer to check a login,
            # such as when its RADIUS server is down. AsyncSSH limits that part.
            give_up = loop.call_later(
                _ANSWER_SECONDS, lambda: verifier.login_started() or limit.reschedule(loop.time()))
            try:
                connection = await asyncssh.connect(**kwargs)
            finally:
                give_up.cancel()
        if verifier.password_refused:
            # Sending it on every connection could lock the account, and nothing would show why.
            _KEY_LOGINS.add(login)
        return connection
    except asyncssh.HostKeyNotVerifiable:
        if verifier.problem:
            raise verifier.problem from None
        raise
    except asyncssh.PermissionDenied as exc:
        if verifier.password_sent:
            _send_another_way(login, plain_first)
        if len(verifier.still_offered) == 2:
            reason = "Password refused. Check it, or reconnect to send it another way."
        elif verifier.agent and verifier.agent.silent:
            reason = "The SSH agent did not answer in time to complete the login."
        else:
            raise
        raise asyncssh.PermissionDenied(reason) from exc
    except (asyncssh.DisconnectError, ConnectionError) as exc:
        # Some devices hang up on a failed login, or take too long to refuse it.
        # Retrying as if the link had dropped would keep sending the same
        # password and could lock the account.
        if not verifier.login_started():
            raise
        _KEY_LOGINS.discard(login)
        reason = getattr(exc, "reason", "")
        if reason == _LOGIN_TIMED_OUT:
            reason = "The device did not answer the login in time."
        elif verifier.password_sent:
            _send_another_way(login, plain_first)
        if reason in ("", _HUNG_UP):
            reason = "The device ended the login. Check the saved login details."
        raise LoginRefused(reason) from exc


def error_text(exc):
    """Some errors, including connection timeouts, carry no message of their own."""
    return str(exc) or ("The connection timed out." if isinstance(exc, TimeoutError) else
                        "The connection was closed." if isinstance(exc, EOFError) else type(exc).__name__)


class _TelnetClient(telnetlib3.TelnetClient):
    """Keep the device's last output when a reset ends the connection. telnetlib3 drops what it has not handled."""
    lost, lost_at, heard, _ended = None, 0.0, 0.0, False

    def data_received(self, data):
        self.heard = time.monotonic()
        super().data_received(data)

    def connection_lost(self, exc):
        if self._ended:
            return
        self._ended = True
        if not exc:
            super().connection_lost(None)
            return
        try:
            # The system keeps output that arrived before a reset, but asyncio does not read it.
            with self.writer.get_extra_info("socket").dup() as rest:
                rest.setblocking(False)
                if data := rest.recv(1 << 24):
                    self.data_received(data)
        except (AttributeError, OSError):
            pass
        self.lost, self.lost_at = exc, time.monotonic()
        self._end()

    def _end(self, _task=None):
        handling = getattr(self, "_rx_task", None)  # telnetlib3's own task for output that has arrived.
        if handling and not handling.done():
            handling.add_done_callback(self._end)
        else:
            super().connection_lost(None)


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
            chunk = bytes(self._buffer[:size])
            del self._buffer[:size]
            return chunk


def _port_ready(port):
    """Whether the port can take data now. A device using flow control can pause it for any length of time."""
    if os.name == "nt":
        return not port.out_waiting
    return bool(select.select([], [port.fileno()], [], 0)[1])


_OUTPUT_BLOCK = 65536


# How recently a device must have sent output, and the user typed, for a reset to be the end of the session.
_PARTING_SECONDS = 2


class SessionWorker(QThread):
    output = Signal(str)
    status = Signal(str)
    error = Signal(str)
    host_key = Signal(str, str)
    changed_host_key = Signal(object)
    ended = Signal()

    def __init__(self, host, known_hosts, parent=None):
        super().__init__(parent)
        self.host, self.known_hosts = host, _trust_source(known_hosts)
        self._loop = self._task = self._writer = self._connection = None
        self._attempt = None
        self._stop = threading.Event()
        self._manual_reconnect = False
        self._restart_requested = False
        self._final_status = "Disconnected"
        self._cols, self._rows = 100, 30
        self._typed = float("-inf")
        self.finished.connect(self._restart_after_finish)

    @property
    def columns(self) -> int:
        """The width the device was told, which its output is laid out for."""
        return self._cols

    def _restart_after_finish(self):
        # A manual retry may have started another run before Qt delivered
        # finished for the previous one. Leave that run's requests alone.
        if self._restart_requested and not self.isRunning():
            self.reconnect()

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
            reason = ""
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
            except (asyncssh.HostKeyNotVerifiable, asyncssh.PermissionDenied, LoginRefused,
                    asyncssh.KeyImportError, ValueError) as exc:
                self._final_status = f"Connection failed: {exc}"
                self.error.emit(str(exc))
                return
            except Exception as exc:
                reason = error_text(exc)
                self._final_status = f"Disconnected: {reason}"
                self.error.emit(reason)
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
            self.status.emit(f"Reconnecting in {delay}s" + (f": {reason}" if reason else ""))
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
            self._connection = await connect_ssh(self.host, self.known_hosts)
            size = self._cols, self._rows
            try:
                process = await self._connection.create_process(
                    term_type="xterm-256color", term_size=size,
                    encoding="utf-8", errors="replace", stderr=asyncssh.STDOUT)
            except (asyncssh.Error, ConnectionError) as exc:
                self._connection.close()
                await self._connection.wait_closed()
                exc = self._connection.get_extra_info("lost") or exc
                reason = getattr(exc, "reason", "")
                if reason == _LINK_LOST or not isinstance(exc, (asyncssh.Error, ConnectionError)):
                    raise exc
                # The device chose this. Reconnecting would only send the password again.
                raise LoginRefused("The device accepted the login but did not open a terminal" +
                                   ("." if reason in ("", _HUNG_UP) else f": {reason}")) from exc
            self._writer = process.stdin
            self._process = process
            reader = process.stdout
        elif protocol == "telnet":
            size = self._cols, self._rows
            clients, self._typed = [], float("-inf")

            def new_client(**settings):
                # By default telnetlib3 can report the size of the terminal PiNT was started from.
                clients.append(_TelnetClient(**settings))
                return clients[0]

            try:
                reader, writer = await asyncio.wait_for(telnetlib3.open_connection(
                    host=self.host.address, port=int(self.host.port), term="xterm-256color",
                    cols=size[0], rows=size[1], encoding="utf8", encoding_errors="replace",
                    # Without this, telnetlib3 uses ASCII unless the device offers binary mode.
                    force_binary=True, connect_minwait=0.1, connect_maxwait=1.0,
                    client_factory=new_client), timeout=15)
            except BaseException:
                # Have an unfinished attempt closed too, or it keeps the device's line in use.
                self._connection = clients[0].writer if clients else None
                raise
            self._writer = self._connection = writer
            writer.set_ext_send_callback(telnetlib3.telopt.NAWS, lambda: (self._rows, self._cols))
        else:
            raise ValueError("Terminal connections support SSH, Telnet and serial")
        self.status.emit("Connected")
        self._final_status = "Disconnected"
        if size != (self._cols, self._rows):
            # The window was resized while the session was opening.
            self.resize(self._cols, self._rows)
        # telnetlib3 is very slow, and can split a character, when more than its
        # read limit is waiting. Its own buffer bounds each read instead.
        limit = 1 << 24 if protocol == "telnet" else _OUTPUT_BLOCK
        while not self._stop.is_set():
            try:
                data = await reader.read(limit)
            except asyncssh.DisconnectError as exc:
                # Many network devices end the connection on logout. A lost link resets or times out.
                if exc.reason == _LINK_LOST:
                    raise
                return "Session ended" + ("" if exc.reason in ("", _HUNG_UP) else f": {exc.reason}")
            if not data:
                if not reader.at_eof():
                    continue  # Only part of a character has arrived.
                break
            for start in range(0, len(data), _OUTPUT_BLOCK):
                self.output.emit(data[start:start + _OUTPUT_BLOCK])
        if protocol == "telnet" and clients[0].lost:
            # A key that reaches a device as it closes the session resets the connection, as a
            # lost link can. It is the end of the session if both were active until then.
            idle = clients[0].lost_at - min(clients[0].heard, self._typed)
            if idle > _PARTING_SECONDS or not isinstance(clients[0].lost, ConnectionError):
                raise clients[0].lost
        if protocol == "ssh":
            try:
                await asyncio.wait_for(process.wait_closed(), timeout=5)
            except TimeoutError:
                pass  # The device finished its output but left the channel open.
            if process.exit_status is not None:
                return f"Session ended (exit {process.exit_status})"
        return "Session ended"

    async def _serial_session(self):
        host = self.host
        device = require_serial_port(host.address)
        if self._stop.is_set():
            return
        paced = host.flow_control != "none"
        try:
            port = serial.Serial(
                port=device, baudrate=host.baud_rate, bytesize=host.data_bits,
                parity=host.parity, stopbits=host.stop_bits, exclusive=True,
                rtscts=host.flow_control == "rtscts", xonxoff=host.flow_control == "xonxoff",
                timeout=0, write_timeout=0 if paced else 0.5)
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
                    ready = bool(pending) and (not paced or _port_ready(port))
                    idle = not data and not ready
                    if ready:
                        written = port.write(pending)
                        if not written and not paced:
                            raise serial.SerialTimeoutException("Serial write timed out.")
                        # Windows still reads this block after write() returns, so keep it until the next one.
                        sent, pending = pending, pending[written:]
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
                self._typed = time.monotonic()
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
            self._task = self._attempt = None
            self._final_status = "Disconnected"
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
