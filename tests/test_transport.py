import asyncio
import errno
from multiprocessing.connection import Listener
from pathlib import Path
import socket
import struct
import sys
import threading
import time

import asyncssh
import pytest
import telnetlib3

from pint_terminal import transport
from pint_terminal.models import Host
from pint_terminal.transfers import TransferClient
from pint_terminal.transport import (LoginRefused, SessionWorker, UnknownHostKey, ChangedHostKey,
                                     connect_ssh, replace_host_key, trust_host_key, _match_known_hosts)


class PasswordServer(asyncssh.SSHServer):
    def begin_auth(self, username):
        return True

    def password_auth_supported(self):
        return True

    def validate_password(self, username, password):
        return username == "tester" and password == "correct"


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["127.0.0.1", "localhost"])
async def test_ssh_unknown_trusted_changed_and_bad_password(tmp_path, address):
    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(PasswordServer, "127.0.0.1", 0, server_host_keys=[key])
    host = Host(name="Test", address=address, port=server.get_port(), username="tester", password="correct")
    known = tmp_path / "known_hosts"
    known.touch()  # The UI creates this file even before any keys are trusted.
    try:
        with pytest.raises(UnknownHostKey) as error:
            await connect_ssh(host, known)
        assert error.value.fingerprint == key.get_fingerprint()
        trust_host_key(host, known, error.value.public_key)
        connection = await connect_ssh(host, known)
        connection.close()
        await connection.wait_closed()
        host.password = "wrong"
        with pytest.raises(asyncssh.PermissionDenied):
            await connect_ssh(host, known)
        with pytest.raises(ChangedHostKey):
            trust_host_key(host, known, asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode())
        changed = asyncssh.generate_private_key("ssh-ed25519")
        known.write_text(f"[{address}]:{host.port} {changed.export_public_key().decode()}")
        with pytest.raises(ChangedHostKey):
            await connect_ssh(host, known)
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize("address,port", [("switch.example.test", 22), ("switch.example.test", 2222), ("2001:db8::1", 2222)])
def test_named_host_approval_preserves_existing_and_revoked_trust(tmp_path, address, port):
    host = Host(name="Named device", address=address, port=port)
    known = tmp_path / "known_hosts"
    known.touch()
    key = asyncssh.generate_private_key("ssh-ed25519")
    exported = key.export_public_key().decode()
    trust_host_key(host, known, exported)
    first = known.read_text()
    trust_host_key(host, known, exported)
    assert known.read_text() == first
    replacement = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode()
    with pytest.raises(ChangedHostKey):
        trust_host_key(host, known, replacement)
    assert known.read_text() == first
    revoked = "@revoked " + first
    known.write_text(revoked)
    with pytest.raises(ChangedHostKey):
        trust_host_key(host, known, exported)
    assert known.read_text() == revoked


@pytest.mark.parametrize("address,network", [("192.0.2.10", "192.0.2.0/24"), ("2001:db8::1", "2001:db8::/32")])
def test_literal_ip_approval_honours_cidr_trust_and_revocation(tmp_path, address, network):
    host = Host(name="Literal address", address=address, port=2222)
    known = tmp_path / "known_hosts"
    key = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode()
    trusted = f"{network} {key}"
    known.write_text(trusted)
    trust_host_key(host, known, key)
    assert known.read_text() == trusted
    known.write_text("@revoked " + trusted)
    with pytest.raises(ChangedHostKey):
        trust_host_key(host, known, key)


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback_trust", [False, True])
@pytest.mark.parametrize("revoked_name", ["localhost", "127.0.0.1"])
async def test_ssh_port_specific_revocation_cannot_be_bypassed(tmp_path, fallback_trust, revoked_name):
    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(PasswordServer, "127.0.0.1", 0, server_host_keys=[key])
    host = Host(name="Revoked host", address="localhost", port=server.get_port(), username="tester", password="correct")
    known = tmp_path / "known_hosts"
    exported = key.export_public_key().decode()
    known.write_text(f"@revoked [{revoked_name}]:{host.port} {exported}" + (f"localhost {exported}" if fallback_trust else ""))
    try:
        if revoked_name == host.address:
            with pytest.raises(ChangedHostKey):
                trust_host_key(host, known, exported)
        with pytest.raises((ChangedHostKey, asyncssh.HostKeyNotVerifiable)):
            await connect_ssh(host, known)
    finally:
        server.close()
        await server.wait_closed()


def test_default_port_callback_retains_explicit_revocation(tmp_path):
    known = tmp_path / "known_hosts"
    key = asyncssh.generate_private_key("ssh-ed25519")
    known.write_text(f"@revoked [localhost]:22 {key.export_public_key().decode()}")
    result = _match_known_hosts(known, "localhost", "127.0.0.1", None)
    assert key.convert_to_public() in result[2]


@pytest.mark.asyncio
async def test_sftp_hostname_can_be_approved_and_reconnected(tmp_path):
    root = tmp_path / "remote"
    root.mkdir()
    (root / "example.bin").write_bytes(b"hostname transfer\x00\xff")
    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(PasswordServer, "127.0.0.1", 0,
        server_host_keys=[key],
        sftp_factory=lambda channel: asyncssh.SFTPServer(channel, chroot=str(root)))
    host = Host(name="Named SFTP", address="localhost", protocol="sftp", port=server.get_port(),
                username="tester", password="correct")
    known = tmp_path / "known_hosts"
    known.touch()
    def transfer():
        with TransferClient(host, known) as client:
            assert "example.bin" in [entry["name"] for entry in client.listdir()]
            client.download("example.bin", tmp_path / "download.bin")
    try:
        with pytest.raises(UnknownHostKey) as error:
            await asyncio.to_thread(transfer)
        trust_host_key(host, known, error.value.public_key)
        await asyncio.to_thread(transfer)
        assert (tmp_path / "download.bin").read_bytes() == (root / "example.bin").read_bytes()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_ssh_terminal_output_and_dimensions(tmp_path):
    key = asyncssh.generate_private_key("ssh-ed25519")
    dimensions = []
    async def shell(process):
        dimensions.append(process.get_terminal_size()[:2])
        process.stdout.write("hello terminal\r\n")
        process.exit(0)
    server = await asyncssh.create_server(PasswordServer, "127.0.0.1", 0, server_host_keys=[key], process_factory=shell)
    host = Host(name="Test", address="127.0.0.1", port=server.get_port(), username="tester", password="correct", auto_reconnect=False)
    known = tmp_path / "known_hosts"
    trust_host_key(host, known, key.export_public_key().decode())
    worker = SessionWorker(host, known)
    worker.resize(110, 42)
    output = []
    worker.output.connect(output.append)
    try:
        result = await worker._session()
        assert "hello terminal" in "".join(output)
        assert dimensions == [(110, 42)]
        assert result == "Session ended (exit 0)"
    finally:
        if worker._connection:
            worker._connection.close()
            await worker._connection.wait_closed()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_telnet_iac_negotiation_and_output(tmp_path, monkeypatch):
    # The device must be told the window's size, even if PiNT was started from a terminal.
    monkeypatch.setattr("telnetlib3.accessories.is_a_tty", lambda: True)
    sizes = []
    async def shell(reader, writer):
        sizes.append((str(writer.get_extra_info("cols")), str(writer.get_extra_info("rows"))))
        writer.write("login: ")
        await writer.drain()
        writer.close()
    server = await telnetlib3.create_server(host="127.0.0.1", port=0, shell=shell, connect_maxwait=0.1)
    host = Host(name="Telnet", address="127.0.0.1", protocol="telnet", port=server.sockets[0].getsockname()[1], auto_reconnect=False)
    worker = SessionWorker(host, tmp_path / "known_hosts")
    worker.resize(97, 41)
    output = []
    worker.output.connect(output.append)
    try:
        await worker._session()
        assert "login: " in "".join(output)
        assert "\xff" not in "".join(output)
        assert sizes == [("97", "41")]
    finally:
        if worker._connection:
            worker._connection.close()
            await worker._connection.wait_closed()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_reconnect_cancel_and_no_disconnected_input(tmp_path):
    host = Host(name="Test", address="127.0.0.1")
    worker = SessionWorker(host, tmp_path / "known_hosts")
    worker._loop = asyncio.get_running_loop()
    calls = []
    async def broken():
        calls.append(1)
        raise OSError("offline")
    worker._session = broken
    worker._task = asyncio.create_task(worker._run_sessions())
    worker.send("must not be buffered")
    await asyncio.sleep(0.02)
    worker.disconnect()
    await worker._task
    assert len(calls) == 1
    assert worker._writer is None


@pytest.mark.asyncio
async def test_normal_logout_does_not_reconnect_and_fatal_error_is_retained(tmp_path):
    worker = SessionWorker(Host(name="Test", address="localhost"), tmp_path / "known_hosts")
    calls = []
    async def logout():
        calls.append(1)
        return "Session ended (exit 0)"
    worker._session = logout
    await worker._run_sessions()
    assert calls == [1]
    assert worker._final_status == "Session ended (exit 0)"
    async def bad_key():
        raise ChangedHostKey("Changed identity")
    worker._session = bad_key
    await worker._run_sessions()
    assert "Changed identity" in worker._final_status


@pytest.mark.asyncio
async def test_connection_timeout_is_explained(tmp_path):
    worker = SessionWorker(Host(name="Test", address="192.0.2.1", auto_reconnect=False), tmp_path / "known_hosts")
    errors = []
    worker.error.connect(errors.append)
    async def unanswered():
        raise TimeoutError
    worker._session = unanswered
    await worker._run_sessions()
    assert errors == ["The connection timed out."]
    assert worker._final_status == "Disconnected: The connection timed out."


def reset(connection):
    """Drop TCP with a reset, as a rebooted device or a lost link would."""
    sock = connection.get_extra_info("socket")
    windows = sys.platform == "win32"
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if windows else "ii", 1, 0))
    # There, abort() shuts the connection down normally before closing it.
    connection._sock.close() if windows else connection.abort()


class DroppingServer(PasswordServer):
    """Ends the connection on a wrong password instead of refusing the login."""

    attempts, how = None, None

    def connection_made(self, connection):
        self.connection = connection

    def validate_password(self, username, password):
        self.attempts.append(password)
        if self.how == "message":
            raise asyncssh.ProtocolError("Too many authentication failures")
        if self.how == "lost message":
            raise asyncssh.ConnectionLost("The connection is closed by SSH Server")
        self.connection._transport.close() if self.how == "close" else reset(self.connection._transport)
        return False


async def ssh_worker(tmp_path, server_factory, **kwargs):
    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(server_factory, "127.0.0.1", 0, server_host_keys=[key], **kwargs)
    host = Host(name="Test", address="127.0.0.1", port=server.get_port(), username="tester", password="correct")
    known = tmp_path / "known_hosts"
    trust_host_key(host, known, key.export_public_key().decode())
    worker = SessionWorker(host, known)
    worker._loop = asyncio.get_running_loop()
    return server, worker


@pytest.fixture
def silent_agent(tmp_path, monkeypatch):
    """An SSH agent that accepts requests and never answers them, as a frozen one does."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    (tmp_path / ".ssh").mkdir()
    if sys.platform == "win32":
        address = rf"\\.\pipe\pint-{tmp_path.name}"
        agent = Listener(address, "AF_PIPE")
    else:
        monkeypatch.chdir(tmp_path)  # A socket's full path can be too long for macOS.
        address, agent = "agent", socket.socket(socket.AF_UNIX)
        agent.bind(address)
        agent.listen()
    monkeypatch.setenv("SSH_AUTH_SOCK", address)
    monkeypatch.setattr(transport._Agent, "_frozen", None)
    yield agent
    agent.close()


def use_agent(monkeypatch, *keys, delay=0, on_request=lambda: None):
    """Give AsyncSSH an SSH agent that lists these keys, and return the links made to it."""
    links = []
    class Agent:
        def __init__(self, _path=""):
            self.closed = False
            links.append(self)
        async def get_keys(self, _identities=None):
            on_request()
            await asyncio.sleep(delay)
            return asyncssh.load_keypairs(list(keys))
        async def bind_session(self, *_args):
            on_request()  # AsyncSSH calls this from 2.25.
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_args):
            self.close()
        def close(self):
            self.closed = True
        async def wait_closed(self):
            pass
    async def connect_agent():
        return Agent()
    monkeypatch.setenv("SSH_AUTH_SOCK", "agent")
    monkeypatch.setattr("asyncssh.connection.SSHAgentClient", Agent)
    monkeypatch.setattr(asyncssh, "connect_agent", connect_agent)
    monkeypatch.setattr(transport._Agent, "_frozen", None)
    return links


async def until(condition, timeout=8):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
@pytest.mark.parametrize("how, reason", [
    ("message", "Too many authentication failures"),
    ("lost message", "The connection is closed by SSH Server"),
    ("close", "Check the saved login details"),
    ("reset", "Connection reset by peer"),
])
async def test_password_is_not_resent_after_the_device_drops_a_login(tmp_path, how, reason):
    attempts = []
    factory = type("Server", (DroppingServer,), {"attempts": attempts, "how": how})
    server, worker = await ssh_worker(tmp_path, factory)
    worker.host.password = "wrong"
    statuses, errors = [], []
    worker.status.connect(statuses.append)
    worker.error.connect(errors.append)
    try:
        await asyncio.wait_for(worker._run_sessions(), 5)
        assert attempts == ["wrong"]
        assert statuses == ["Connecting"]
        assert len(errors) == 1 and (reason in errors[0] or how == "reset")
        assert worker._final_status == f"Connection failed: {errors[0]}"
        with pytest.raises(LoginRefused):
            await connect_ssh(worker.host, worker.known_hosts)
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_slow_login_is_given_time_and_never_resent(tmp_path, monkeypatch):
    attempts, seconds = [], [0.6]
    class SlowServer(PasswordServer):
        async def validate_password(self, username, password):
            attempts.append(password)
            await asyncio.sleep(seconds[0])
            return super().validate_password(username, password)
    monkeypatch.setattr(transport, "_ANSWER_SECONDS", 0.3)
    monkeypatch.setattr(transport, "_PLAIN_LOGINS", set())
    server, worker = await ssh_worker(tmp_path, SlowServer)
    errors = []
    worker.error.connect(errors.append)
    try:
        connection = await connect_ssh(worker.host, worker.known_hosts)
        connection.close()
        await connection.wait_closed()
        attempts.clear()
        seconds[0] = 30
        monkeypatch.setattr(transport, "_LOGIN_SECONDS", 0.5)
        await asyncio.wait_for(worker._run_sessions(), 5)
        assert attempts == ["correct"]
        assert errors == ["The device did not answer the login in time."]
        assert not transport._PLAIN_LOGINS  # A slow answer is not a refusal.
    finally:
        server.close()


@pytest.mark.asyncio
async def test_device_that_never_answers_times_out(tmp_path, monkeypatch):
    monkeypatch.setattr(transport, "_ANSWER_SECONDS", 0.3)
    closed = asyncio.Event()
    async def silent(reader, writer):
        await reader.read()
        writer.close()
        closed.set()
    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    host = Host(name="Test", address="127.0.0.1", port=server.sockets[0].getsockname()[1], password="secret")
    try:
        async with asyncio.timeout(5):
            with pytest.raises(TimeoutError):
                await connect_ssh(host, tmp_path / "known_hosts")
            await closed.wait()
    finally:
        server.close()


@pytest.mark.asyncio
async def test_connection_lost_before_login_is_retried(tmp_path):
    connections = []
    async def hang_up(_reader, writer):
        connections.append(1)
        writer.close()
    server = await asyncio.start_server(hang_up, "127.0.0.1", 0)
    host = Host(name="Test", address="127.0.0.1", port=server.sockets[0].getsockname()[1], password="secret")
    worker = SessionWorker(host, tmp_path / "known_hosts")
    worker._loop = asyncio.get_running_loop()
    task = worker._task = asyncio.create_task(worker._run_sessions())
    try:
        await until(lambda: len(connections) >= 2)
    finally:
        worker.disconnect()
        await task
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("how, ending", [
    ("close", "Session ended"),
    ("message", "Session ended: The connection is closed by SSH Server"),
    ("empty message", "Session ended"),
    ("reset", None),
    ("silence", None),
])
async def test_only_a_lost_session_reconnects(tmp_path, monkeypatch, how, ending):
    connect = asyncssh.connect
    monkeypatch.setattr(asyncssh, "connect", lambda **options: connect(**{**options, "keepalive_interval": 0.1}))
    sessions = []
    async def shell(process):
        connection = process.channel.get_connection()
        sessions.append(connection)
        process.stdout.write("switch# ")
        if len(sessions) == 1:
            await process.stdin.readline()
            # Many network devices end the connection on logout without closing the SSH channel.
            if "message" in how:
                reason = "The connection is closed by SSH Server" if how == "message" else ""
                connection._send_disconnect(asyncssh.DISC_CONNECTION_LOST, reason, "en")
                connection._force_close(None)
            elif how == "silence":
                connection._transport.pause_reading()
            else:
                connection._transport.close() if how == "close" else reset(connection._transport)
        await asyncio.sleep(30)
    server, worker = await ssh_worker(tmp_path, PasswordServer, process_factory=shell)
    output, statuses = [], []
    worker.output.connect(output.append)
    worker.status.connect(statuses.append)
    task = worker._task = asyncio.create_task(worker._run_sessions())
    try:
        await until(lambda: "switch# " in "".join(output))
        worker.send("exit\n")
        if ending:
            await asyncio.wait_for(task, 5)
            assert worker._final_status == ending
            assert statuses == ["Connecting", "Connected"] and len(sessions) == 1
        else:
            await until(lambda: len(sessions) == 2)
            assert statuses[2].startswith("Reconnecting in 1s: ")
    finally:
        worker.disconnect()
        await asyncio.wait_for(task, 5)
        for connection in sessions:
            connection.abort()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("how, reason", [
    ("close", "."),
    ("reset", "."),
    ("message", ": No free vty lines"),
    ("message before", ": No free vty lines"),
    ("refuse", ": Session refused"),
    ("silence", None),
])
async def test_password_is_not_resent_after_a_login_that_opens_no_terminal(tmp_path, monkeypatch, how, reason):
    real_connect = asyncssh.connect
    async def connect(**options):
        connection = await real_connect(**{**options, "keepalive_interval": 0.1})
        if how == "message before":
            connection._force_close(asyncssh.ConnectionLost("No free vty lines"))
        return connection
    monkeypatch.setattr(asyncssh, "connect", connect)
    logins = []
    class Server(PasswordServer):
        def connection_made(self, connection):
            self.connection = connection
        def validate_password(self, username, password):
            logins.append(password)
            return super().validate_password(username, password)
        def session_requested(self):
            if how == "silence":
                self.connection._transport.pause_reading()
                return asyncio.sleep(30, False)
            if how == "message":
                self.connection._send_disconnect(asyncssh.DISC_CONNECTION_LOST, "No free vty lines", "en")
                self.connection._force_close(None)
            elif how != "refuse":
                self.connection._transport.close() if how == "close" else reset(self.connection._transport)
            return False
    server, worker = await ssh_worker(tmp_path, Server)
    statuses, errors = [], []
    worker.status.connect(statuses.append)
    worker.error.connect(errors.append)
    task = worker._task = asyncio.create_task(worker._run_sessions())
    try:
        if reason is None:  # The link was lost, so trying again is right.
            await until(lambda: len(logins) == 2)
            return
        await asyncio.wait_for(task, 5)
        assert logins == ["correct"] and statuses == ["Connecting"]
        assert errors == ["The device accepted the login but did not open a terminal" + reason]
        assert worker._final_status == f"Connection failed: {errors[0]}"
    finally:
        worker.disconnect()
        await task
        server.close()


@pytest.mark.asyncio
async def test_output_ending_without_a_closed_channel_is_a_logout(tmp_path, monkeypatch):
    async def shell(process):
        process.stdout.write("bye\r\n")
        process.stdout.write_eof()
        await asyncio.sleep(30)
    real_wait_for = asyncio.wait_for
    monkeypatch.setattr(asyncio, "wait_for", lambda task, timeout: real_wait_for(task, 0.2 if timeout == 5 else timeout))
    server, worker = await ssh_worker(tmp_path, PasswordServer, process_factory=shell)
    try:
        assert await worker._session() == "Session ended"
    finally:
        worker._connection.abort()
        server.close()


@pytest.mark.asyncio
async def test_window_resized_while_connecting_is_sent_to_the_device(tmp_path):
    sizes = []
    async def shell(process):
        sizes.append(process.get_terminal_size()[:2])
        try:
            await process.stdin.read()
        except asyncssh.TerminalSizeChanged as change:
            sizes.append((change.width, change.height))
        process.exit(0)
    server, worker = await ssh_worker(tmp_path, PasswordServer, process_factory=shell)
    worker.resize(80, 24)
    create_process = asyncssh.SSHClientConnection.create_process
    async def resized(connection, *args, **kwargs):
        process = await create_process(connection, *args, **kwargs)
        worker.resize(132, 50)
        await asyncio.sleep(0)
        return process
    asyncssh.SSHClientConnection.create_process = resized
    try:
        assert await asyncio.wait_for(worker._session(), 5) == "Session ended (exit 0)"
        assert sizes == [(80, 24), (132, 50)]
    finally:
        asyncssh.SSHClientConnection.create_process = create_process
        worker._connection.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_personal_ssh_config_does_not_change_a_saved_device(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    config = tmp_path / ".ssh" / "config"
    config.parent.mkdir()
    # The first line is valid for OpenSSH but not for AsyncSSH.
    config.write_text("ServerAliveInterval 1m\nHost 127.0.0.1\n  Port 1\n  User someone-else\n")
    server, worker = await ssh_worker(tmp_path, PasswordServer)
    try:
        connection = await connect_ssh(worker.host, worker.known_hosts)
        assert connection.get_extra_info("username") == "tester"
        connection.close()
        await connection.wait_closed()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_personal_certificate_files_do_not_stop_connections(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    # AsyncSSH reads both by default, but needs a library that PiNT does not include.
    (tmp_path / ".ssh" / "crt").mkdir(parents=True)
    (tmp_path / ".ssh" / "ca-bundle.crt").write_text("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n")
    server, worker = await ssh_worker(tmp_path, PasswordServer)
    try:
        connection = await connect_ssh(worker.host, worker.known_hosts)
        connection.close()
        await connection.wait_closed()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("saved", [False, True], ids=["new device", "saved device"])
@pytest.mark.parametrize("kex, cipher", [
    ("group14-sha1", "aes128-ctr"), ("group1-sha1", "3des-cbc"), ("group1-sha1", "aes128-cbc"),
    ("group-exchange-sha1", "aes192-cbc"), ("group-exchange-sha1", "aes256-cbc")])
async def test_older_device_can_be_reached(tmp_path, kex, cipher, saved):
    key = asyncssh.generate_private_key("ssh-rsa")
    server = await asyncssh.create_server(
        PasswordServer, "127.0.0.1", 0, server_host_keys=[key], server_host_key_algs=["ssh-rsa"],
        kex_algs=[f"diffie-hellman-{kex}"], mac_algs=["hmac-sha1"], encryption_algs=[cipher])
    host = Host(name="Old", address="127.0.0.1", port=server.get_port(), username="tester", password="correct")
    known = tmp_path / "known_hosts"
    try:
        if saved:
            trust_host_key(host, known, key.export_public_key().decode())
        else:
            with pytest.raises(UnknownHostKey) as error:
                await connect_ssh(host, known)
            assert error.value.fingerprint == key.get_fingerprint()
            trust_host_key(host, known, error.value.public_key)
        connection = await connect_ssh(host, known)
        connection.close()
        await connection.wait_closed()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("others, shown", [([], "ssh-dss"), (["ssh-rsa"], "ssh-rsa")], ids=["only DSA", "DSA and RSA"])
async def test_new_device_with_a_dsa_key_can_be_approved(tmp_path, others, shown):
    keys = [asyncssh.generate_private_key(name) for name in ["ssh-dss", *others]]
    server = await asyncssh.create_server(PasswordServer, "127.0.0.1", 0, server_host_keys=keys,
                                          server_host_key_algs=["ssh-dss", *others])
    host = Host(name="Older", address="127.0.0.1", port=server.get_port(), username="tester", password="correct")
    known = tmp_path / "known_hosts"
    try:
        with pytest.raises(UnknownHostKey) as new:
            await connect_ssh(host, known)
        assert new.value.public_key.split()[0] == shown
        trust_host_key(host, known, new.value.public_key)
        connection = await connect_ssh(host, known)
        connection.close()
        await connection.wait_closed()
    finally:
        server.close()


@pytest.mark.asyncio
async def test_older_types_are_only_a_last_choice(tmp_path, monkeypatch):
    chosen, get_kex = [], asyncssh.connection.get_kex
    monkeypatch.setattr("asyncssh.connection.get_kex", lambda conn, name: (chosen.append(name), get_kex(conn, name))[1])
    server, worker = await ssh_worker(
        tmp_path, PasswordServer, encryption_algs=["3des-cbc", "aes256-cbc", "aes128-ctr"],
        kex_algs=["diffie-hellman-group1-sha1", "diffie-hellman-group-exchange-sha1", "diffie-hellman-group14-sha1"])
    try:
        connection = await connect_ssh(worker.host, worker.known_hosts)
        cipher = connection.get_extra_info("send_cipher")
        connection.close()
        await connection.wait_closed()
        assert (set(chosen), cipher) == ({b"diffie-hellman-group14-sha1"}, "aes128-ctr")
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["chosen", "default", "agent"])
@pytest.mark.parametrize("accepts, announced, expected", [
    (["ssh-rsa"], False, "ssh-rsa"),
    (["ssh-rsa"], True, "ssh-rsa"),
    (["ssh-rsa", "rsa-sha2-256"], True, "rsa-sha2-256"),
    (["rsa-sha2-256"], True, "rsa-sha2-256"),
], ids=["older", "only SHA-1", "both", "modern"])
async def test_rsa_key_login_uses_the_best_signature_a_device_takes(
        tmp_path, monkeypatch, source, accepts, announced, expected):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    key = asyncssh.generate_private_key("ssh-rsa")
    (tmp_path / ".ssh").mkdir()
    if source != "agent":
        key.write_private_key(tmp_path / ".ssh" / ("id_rsa" if source == "default" else "chosen"))
    else:
        use_agent(monkeypatch, key)
    tried = []
    choose = asyncssh.public_key.SSHKeyPair.set_sig_algorithm
    monkeypatch.setattr(asyncssh.public_key.SSHKeyPair, "set_sig_algorithm",
                        lambda pair, name: (tried.append(name.decode()), choose(pair, name))[1])
    class Server(PasswordServer):
        def connection_made(self, conn):
            if not announced:
                conn._send_ext_info = lambda: None  # Older devices do not say which signatures they take.
        def password_auth_supported(self):
            return False
        def public_key_auth_supported(self):
            return True
        def validate_public_key(self, username, offered):
            return offered == key.convert_to_public()
    server, worker = await ssh_worker(tmp_path, Server, pubkey_signature_algs=accepts)
    worker.host.password = ""
    if source == "chosen":
        worker.host.key_path = str(tmp_path / ".ssh" / "chosen")
    try:
        connection = await connect_ssh(worker.host, worker.known_hosts)
        connection.close()
        await connection.wait_closed()
        assert tried == [expected]
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_device_keeps_its_saved_key_when_it_has_others(tmp_path):
    saved, other = asyncssh.generate_private_key("ssh-rsa"), asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(PasswordServer, "127.0.0.1", 0, server_host_keys=[other, saved],
                                          server_host_key_algs=["ssh-ed25519", "ssh-rsa", "rsa-sha2-256"])
    host = Host(name="Test", address="127.0.0.1", port=server.get_port(), username="tester", password="correct")
    known = tmp_path / "known_hosts"
    trust_host_key(host, known, saved.export_public_key().decode())
    try:
        connection = await connect_ssh(host, known)
        used = connection.get_server_host_key(), connection._server_host_key_alg
        connection.close()
        await connection.wait_closed()
        assert used == (saved.convert_to_public(), b"rsa-sha2-256")
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_changed_key_can_be_approved_for_a_name_with_capitals(tmp_path):
    old, new = (asyncssh.generate_private_key("ssh-ed25519") for _ in range(2))
    server = await asyncssh.create_server(PasswordServer, "127.0.0.1", 0, server_host_keys=[new])
    host = Host(name="Test", address="LocalHost", port=server.get_port(), username="tester", password="correct")
    known = tmp_path / "known_hosts"
    trust_host_key(host, known, old.export_public_key().decode())
    try:
        with pytest.raises(ChangedHostKey) as error:
            await connect_ssh(host, known)
        assert error.value.public_key
        replace_host_key(host, known, error.value)
        # 0.7.2 finds a name only in the case it was typed.
        assert known.read_text() == f"[LocalHost]:{host.port} {new.export_public_key().decode()}"
        connection = await connect_ssh(host, known)
        connection.close()
        await connection.wait_closed()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("chosen_key", [False, True])
async def test_saved_password_is_offered_before_default_keys(tmp_path, monkeypatch, chosen_key):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    folder = tmp_path / ".ssh"
    folder.mkdir()
    for name, kind in [("id_ed25519", "ssh-ed25519"), ("id_ecdsa", "ecdsa-sha2-nistp256"), ("id_rsa", "ssh-rsa")]:
        asyncssh.generate_private_key(kind).write_private_key(folder / name)
    tried = []
    class Server(PasswordServer):
        def public_key_auth_supported(self):
            return True
        def validate_public_key(self, username, key):
            tried.append("key")
            return False
        def validate_password(self, username, password):
            tried.append("password")
            return super().validate_password(username, password)
    server, worker = await ssh_worker(tmp_path, Server)
    if chosen_key:
        worker.host.key_path = str(folder / "id_ed25519")
    try:
        connection = await connect_ssh(worker.host, worker.known_hosts)
        connection.close()
        await connection.wait_closed()
        assert tried == (["key", "password"] if chosen_key else ["password"])
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("kinds", [("password", "keyboard"), ("password",), ("keyboard",)], ids=" and ".join)
async def test_refused_password_is_sent_only_once_while_a_key_works(tmp_path, monkeypatch, kinds):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    monkeypatch.setattr(transport, "_KEY_LOGINS", set())
    (tmp_path / ".ssh").mkdir()
    asyncssh.generate_private_key("ssh-ed25519").write_private_key(tmp_path / ".ssh" / "id_ed25519")
    sent, hang_up = [], []
    class Server(PasswordServer):
        def connection_made(self, connection):
            self.connection = connection
        def password_auth_supported(self):
            return "password" in kinds
        def kbdint_auth_supported(self):
            return "keyboard" in kinds
        def get_kbdint_challenge(self, *_args):
            return "", "", "en", [("Password: ", False)]
        def validate_kbdint_response(self, username, responses):
            return self.validate_password(username, *responses)
        def validate_password(self, username, password):
            sent.append(password)
            return super().validate_password(username, password)
        def public_key_auth_supported(self):
            return True
        def validate_public_key(self, _username, _key):
            if hang_up:
                raise asyncssh.ProtocolError("Too many authentication failures")
            return True
    server, worker = await ssh_worker(tmp_path, Server)
    async def connect(password):
        worker.host.password = password
        connection = await connect_ssh(worker.host, worker.known_hosts)
        connection.close()
        await connection.wait_closed()
    try:
        for _ in range(3):
            await connect("old")
        assert sent == ["old"]
        # One that works is still sent first every time.
        await connect("correct")
        await connect("correct")
        assert sent == ["old", "correct", "correct"]
        # Too many keys for the device: go back to starting with the password.
        hang_up.append(True)
        with pytest.raises(LoginRefused):
            await connect("old")
        assert sent == ["old", "correct", "correct"]
        hang_up.clear()
        await connect("old")
        assert sent == ["old", "correct", "correct", "old"]
    finally:
        server.close()
        await server.wait_closed()


class PasswordKindsServer(PasswordServer):
    """A device can offer both kinds of password login and accept only one of them."""
    offers, accepts, hangs_up, sent = "both", "", False, []
    def password_auth_supported(self):
        return self.offers != "interactive"
    def kbdint_auth_supported(self):
        return self.offers != "plain"
    def get_kbdint_challenge(self, *_args):
        return "", "", "en", [("Password: ", False)]
    def validate_kbdint_response(self, username, responses):
        return self.check("interactive", username, *responses)
    def validate_password(self, username, password):
        return self.check("plain", username, password)
    def check(self, kind, username, password):
        self.sent.append(kind)
        accepted = self.accepts == kind and super().validate_password(username, password)
        if self.hangs_up and not accepted:
            raise asyncssh.ProtocolError("Too many authentication failures")
        return accepted


@pytest.mark.asyncio
@pytest.mark.parametrize("offers, accepts, hangs_up, expected", [
    # A refused password is sent once for each connection. The next one tries the other kind.
    ("both", "interactive", False, [["interactive"], ["interactive"]]),
    ("both", "plain", False, [["interactive", "refused"], ["plain"], ["plain"]]),
    ("both", "plain", True, [["interactive", "refused"], ["plain"], ["plain"]]),
    ("both", "neither", False, [["interactive", "refused"], ["plain", "refused"], ["interactive", "refused"]]),
    ("plain", "neither", False, [["plain", "refused"], ["plain", "refused"]]),
    ("interactive", "neither", False, [["interactive", "refused"], ["interactive", "refused"]]),
], ids=["takes interactive", "takes plain", "takes plain or hangs up", "wrong password", "only plain", "only interactive"])
@pytest.mark.parametrize("key", [False, True], ids=["password", "chosen key and password"])
async def test_device_that_takes_one_kind_of_password_can_be_reached(
        tmp_path, monkeypatch, key, offers, accepts, hangs_up, expected):
    monkeypatch.setattr(transport, "_PLAIN_LOGINS", set())
    for name, value in (("offers", offers), ("accepts", accepts), ("hangs_up", hangs_up)):
        monkeypatch.setattr(PasswordKindsServer, name, value)
    server, worker = await ssh_worker(tmp_path, PasswordKindsServer)
    if key:
        asyncssh.generate_private_key("ssh-ed25519").write_private_key(tmp_path / "chosen")
        worker.host.key_path = str(tmp_path / "chosen")
    seen = []
    try:
        for _ in expected:
            monkeypatch.setattr(PasswordKindsServer, "sent", [])
            try:
                connection = await connect_ssh(worker.host, worker.known_hosts)
                connection.close()
                await connection.wait_closed()
            except asyncssh.PermissionDenied as exc:
                assert ("reconnect to send it another way" in str(exc)) == (offers == "both")
                PasswordKindsServer.sent.append("refused")
            except LoginRefused:
                assert hangs_up
                PasswordKindsServer.sent.append("refused")
            seen.append(PasswordKindsServer.sent)
        assert seen == expected
    finally:
        server.close()


@pytest.mark.asyncio
async def test_sessions_refused_together_all_send_the_password_another_way_next(tmp_path, monkeypatch):
    monkeypatch.setattr(transport, "_PLAIN_LOGINS", set())
    monkeypatch.setattr(PasswordKindsServer, "accepts", "plain")
    monkeypatch.setattr(PasswordKindsServer, "sent", [])
    server, worker = await ssh_worker(tmp_path, PasswordKindsServer)
    try:
        refused = await asyncio.gather(*(connect_ssh(worker.host, worker.known_hosts) for _ in range(2)),
                                       return_exceptions=True)
        assert [type(error) for error in refused] == [asyncssh.PermissionDenied] * 2
        connection = await connect_ssh(worker.host, worker.known_hosts)
        connection.close()
        await connection.wait_closed()
        assert PasswordKindsServer.sent == ["interactive", "interactive", "plain"]
    finally:
        server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("blocks", [False, True], ids=["", "blocking"])
@pytest.mark.parametrize("source", ["default", "chosen", "chosen but refused", "none"])
async def test_silent_ssh_agent_does_not_stop_a_login(tmp_path, monkeypatch, silent_agent, source, blocks):
    monkeypatch.setattr(transport, "_AGENT_SECONDS", 0.5)
    answer = threading.Event()
    if blocks:
        # Asking an agent on Windows stops the whole thread, which nothing can interrupt.
        async def request(*_args):
            answer.wait(8)
            raise ValueError
        monkeypatch.setattr(asyncssh.agent.SSHAgentClient, "_make_request", request)
    if source != "none":
        asyncssh.generate_private_key("ssh-ed25519").write_private_key(
            tmp_path / ".ssh" / ("id_ed25519" if source == "default" else "chosen"))
    class Server(PasswordServer):
        def public_key_auth_supported(self):
            return True
        def validate_public_key(self, _username, _key):
            return bool(accepted)
    accepted = [True] if source in ("default", "chosen") else []
    server, worker = await ssh_worker(tmp_path, Server)
    worker.host.password = ""
    if source.startswith("chosen"):
        worker.host.key_path = str(tmp_path / ".ssh" / "chosen")
    async def login():
        if accepted:
            connection = await asyncio.wait_for(connect_ssh(worker.host, worker.known_hosts), 5)
            connection.close()
            await connection.wait_closed()
        else:
            with pytest.raises(asyncssh.PermissionDenied, match="SSH agent did not answer"):
                await asyncio.wait_for(connect_ssh(worker.host, worker.known_hosts), 5)
    try:
        await login()
        frozen = transport._Agent._frozen
        assert (frozen is None) == (source == "chosen")  # The agent is not asked while a chosen key works.
        if blocks and frozen:
            # Nor is it asked again while that question is still waiting. The thread cannot keep the app open.
            await login()
            assert transport._Agent._frozen is frozen and frozen.daemon
        if source == "none":
            # An agent that answers again, such as once it is unlocked, is used by the next login.
            answer.set()
            if sys.platform == "win32":
                silent_agent.close()
            frozen.join(5)
            assert not frozen.is_alive()
            use_agent(monkeypatch, asyncssh.generate_private_key("ssh-ed25519"))
            accepted.append(True)
            await login()
    finally:
        answer.set()
        server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("slow", ["bind", "list", "sign", "combined"])
async def test_real_agent_requests_share_one_deadline_even_if_probe_would_answer(monkeypatch, slow):
    # A responsive probe says nothing about the second link, or later requests.
    use_agent(monkeypatch)
    monkeypatch.setattr(transport, "_AGENT_SECONDS", 0.3)
    release = threading.Event()
    calls = []
    key = asyncssh.generate_private_key("ssh-ed25519")

    class Agent:
        async def request(self, name):
            calls.append((name, threading.get_ident()))
            if name == slow:
                release.wait(1.5)  # A synchronous read on Windows blocks its entire thread.
            elif slow == "combined":
                await asyncio.sleep(0.19)

        async def bind_session(self, *args):
            await self.request("bind")

        async def get_keys(self, identities):
            await self.request("list")
            return [asyncssh.agent.SSHAgentKeyPair(self, key.algorithm, key.public_data, b"test")]

        async def sign(self, *args):
            await self.request("sign")
            return b"late reply"

        def close(self):
            calls.append(("close", threading.get_ident()))

        async def wait_closed(self):
            pass

    agent = transport._Agent(Agent(), wanted=True)
    started = time.monotonic()
    try:
        with pytest.raises(ValueError, match="agent did not answer"):
            await agent.bind_session(b"host", b"session", b"signature")
            pair, = await agent.get_keys()
            await pair.sign_async(b"test")
        agent.close()
        await agent.wait_closed()
        assert time.monotonic() - started < 1.2
        assert agent.silent
        with pytest.raises(ValueError):
            await agent.get_keys()
    finally:
        release.set()
        agent.close()
    await until(lambda: calls[-1][0] == "close", timeout=2)
    expected = {"bind": ["bind"], "list": ["bind", "list"], "combined": ["bind", "list"],
                "sign": ["bind", "list", "sign"]}
    assert [name for name, _ in calls] == expected[slow] + ["close"]
    assert len({thread for _, thread in calls}) == 1 and calls[0][1] != threading.get_ident()


@pytest.mark.asyncio
async def test_agent_stalling_at_signature_falls_back_to_default_key(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("SSH_AUTH_SOCK", "test-agent")
    monkeypatch.setattr(transport._Agent, "_frozen", None)
    monkeypatch.setattr(transport, "_AGENT_SECONDS", 0.4)
    folder = tmp_path / ".ssh"
    folder.mkdir()
    default, offered = (asyncssh.generate_private_key("ssh-ed25519") for _ in range(2))
    default.write_private_key(folder / "id_ed25519")
    asked, release = threading.Event(), threading.Event()

    class Agent(asyncssh.agent.SSHAgentClient):
        async def bind_session(self, *args):
            raise ValueError("Unsupported extension")

        async def get_keys(self, identities=None):
            return [asyncssh.agent.SSHAgentKeyPair(self, offered.algorithm, offered.public_data, b"test")]

        async def sign(self, *args):
            asked.set()
            release.wait(5)
            raise ValueError("Agent is locked")

    class Server(PasswordServer):
        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return key in (offered.convert_to_public(), default.convert_to_public())

    monkeypatch.setattr("asyncssh.connection.SSHAgentClient", Agent)
    server, worker = await ssh_worker(tmp_path, Server)
    worker.host.password = ""
    try:
        async with asyncio.timeout(3):
            connection = await connect_ssh(worker.host, worker.known_hosts)
            connection.close()
            await connection.wait_closed()
        assert asked.is_set()
    finally:
        release.set()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_cancelled_agent_request_cannot_leave_a_blocked_worker_per_reconnect(monkeypatch):
    monkeypatch.setattr(transport._Agent, "_frozen", None)
    started, release, closed = threading.Event(), threading.Event(), threading.Event()
    calls = []

    class Agent:
        async def get_keys(self, identities):
            calls.append(threading.get_ident())
            started.set()
            release.wait(3)
            return []

        def close(self):
            closed.set()

        async def wait_closed(self):
            pass

    first = transport._Agent(Agent(), wanted=True)
    second = transport._Agent(Agent(), wanted=True)
    try:
        job = asyncio.create_task(first.get_keys())
        await until(started.is_set, timeout=2)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        # AsyncSSH can await shutdown before its scheduled close callback runs.
        await first.wait_closed()
        first.close()
        with pytest.raises(ValueError, match="agent did not answer"):
            await asyncio.wait_for(second.get_keys(), 0.8)
        assert len(calls) == 1
    finally:
        release.set()
        first.close()
        second.close()
    await until(closed.is_set, timeout=2)


@pytest.mark.asyncio
async def test_sessions_opened_together_can_all_use_a_slow_agent(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    key = asyncssh.generate_private_key("ssh-ed25519")
    use_agent(monkeypatch, key, delay=0.2)
    class Server(PasswordServer):
        def public_key_auth_supported(self):
            return True
        def validate_public_key(self, _username, offered):
            return offered == key.convert_to_public()
    server, worker = await ssh_worker(tmp_path, Server)
    worker.host.password = ""
    try:
        for connection in await asyncio.gather(*(connect_ssh(worker.host, worker.known_hosts) for _ in range(3))):
            connection.close()
            await connection.wait_closed()
    finally:
        server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted, password, expected", [
    ("chosen", "", ["chosen"]),
    ("agent", "", ["chosen", "agent"]),
    ("password", "correct", ["chosen", "password"]),
])
async def test_chosen_key_is_offered_before_the_agents_keys(tmp_path, monkeypatch, accepted, password, expected):
    chosen, other = (asyncssh.generate_private_key("ssh-ed25519") for _ in range(2))
    chosen.write_private_key(tmp_path / "chosen")
    asked, tried = [], []
    agents = use_agent(monkeypatch, other, on_request=lambda: asked.append(list(tried)))
    class Server(PasswordServer):
        def public_key_auth_supported(self):
            return True
        def validate_public_key(self, username, key):
            name = "chosen" if key == chosen.convert_to_public() else "agent"
            if name not in tried:  # An accepted key is checked again when it signs.
                tried.append(name)
            return name == accepted
        def validate_password(self, username, password):
            tried.append("password")
            return super().validate_password(username, password)
    server, worker = await ssh_worker(tmp_path, Server)
    worker.host.key_path, worker.host.password = str(tmp_path / "chosen"), password
    try:
        connection = await asyncio.wait_for(connect_ssh(worker.host, worker.known_hosts), 5)
        connection.close()
        await connection.wait_closed()
        assert tried == expected
        # An agent can wait for its owner to unlock it, so it is not asked while the chosen key may work.
        assert bool(asked) == (accepted == "agent") and all(already == ["chosen"] for already in asked)
        assert agents and all(agent.closed for agent in agents)
    finally:
        server.close()


@pytest.mark.asyncio
async def test_reconnect_status_explains_the_failure(tmp_path):
    worker = SessionWorker(Host(name="Test", address="missing.example"), tmp_path / "known_hosts")
    worker._loop = asyncio.get_running_loop()
    async def unreachable():
        raise OSError("nodename nor servname provided, or not known")
    worker._session = unreachable
    statuses = []
    def status(text):
        statuses.append(text)
        if text.startswith("Reconnecting"):
            worker.disconnect()
    worker.status.connect(status)
    worker._task = asyncio.create_task(worker._run_sessions())
    await asyncio.wait_for(worker._task, 5)
    assert statuses == ["Connecting", "Reconnecting in 1s: nodename nor servname provided, or not known"]


async def telnet_session(tmp_path, device, on_output=None):
    """Run a session against a device that never negotiates, and return its output and result."""
    server = await asyncio.start_server(device, "127.0.0.1", 0)
    host = Host(name="Telnet", address="127.0.0.1", protocol="telnet", auto_reconnect=False,
                port=server.sockets[0].getsockname()[1])
    worker = SessionWorker(host, tmp_path / "known_hosts")
    worker._loop = asyncio.get_running_loop()
    output = []
    def receive(text):
        output.append(text)
        if on_output:
            on_output(worker, text)
    worker.output.connect(receive)
    try:
        result = await asyncio.wait_for(worker._session(), 30)
    finally:
        if worker._connection:
            worker._connection.close()
        server.close()
        await server.wait_closed()
    return output, result


@pytest.mark.asyncio
async def test_telnet_text_is_utf8_without_binary_negotiation(tmp_path):
    typed = []
    async def device(reader, writer):
        writer.write("Zürich 21°C £# ".encode())
        while not (typed and typed[-1].endswith(b"\r")):
            data = await reader.read(100)
            typed.append(data.rpartition(b"\xff")[2] if b"\xff" in data else data)
        writer.close()
    output, result = await telnet_session(tmp_path, device,
                                          lambda worker, text: worker.send("£5\r") if "#" in text else None)
    assert "".join(output) == "Zürich 21°C £# "
    assert b"".join(typed).endswith("£5\r".encode())
    assert result == "Session ended"


@pytest.mark.asyncio
async def test_cancelled_telnet_attempt_releases_the_line(tmp_path):
    opened, released = asyncio.Event(), asyncio.Event()
    async def device(reader, writer):
        opened.set()
        await reader.read()
        writer.close()
        released.set()
    server = await asyncio.start_server(device, "127.0.0.1", 0)
    worker = SessionWorker(Host(name="Console server", address="127.0.0.1", protocol="telnet",
                                port=server.sockets[0].getsockname()[1]), tmp_path / "known_hosts")
    worker._loop = asyncio.get_running_loop()
    statuses = []
    worker.status.connect(statuses.append)
    task = worker._task = asyncio.create_task(worker._run_sessions())
    try:
        await asyncio.wait_for(opened.wait(), 5)
        worker.disconnect()
        await asyncio.wait_for(task, 5)
        await asyncio.wait_for(released.wait(), 2)
        assert statuses == ["Connecting"]
    finally:
        server.close()


@pytest.mark.asyncio
async def test_split_telnet_character_does_not_end_the_session(tmp_path):
    async def device(_reader, writer):
        line = "─".encode()
        for part in (b"table ", line[:1], line[1:2], line[2:] + b" done"):
            writer.write(part)
            await writer.drain()
            await asyncio.sleep(0.1)
        writer.close()
    output, result = await telnet_session(tmp_path, device)
    assert "".join(output) == "table ─ done"
    assert result == "Session ended"


@pytest.mark.asyncio
async def test_large_telnet_output_is_complete_and_sent_on_in_blocks(tmp_path):
    text = "".join(f"{number:06d} Zürich ─ interface counters\r\n" for number in range(50000))
    async def device(_reader, writer):
        writer.write(text.encode())
        await writer.drain()
        writer.close()
    started = time.process_time()
    output, _ = await telnet_session(tmp_path, device)
    assert "".join(output) == text
    assert max(map(len, output)) <= 65536
    # Normally about 0.1 seconds. Small reads need more than 5.
    assert time.process_time() - started < 3


def hanging_up_device(output, typed=b"exit\r", reset=False):
    """A device in its own thread, which closes the connection as soon as it has read what was typed."""
    listener, closed = socket.create_server(("127.0.0.1", 0)), threading.Event()
    def run():
        connection = listener.accept()[0]
        listener.close()
        connection.sendall(b"switch# ")
        received = b""
        while typed not in received:
            data = connection.recv(1)
            if not data:
                return connection.close()
            received += data
        connection.sendall(output)
        if reset:
            linger = struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0)
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
        connection.close()
        closed.set()
    threading.Thread(target=run, daemon=True).start()
    return Host(name="Telnet", address="127.0.0.1", protocol="telnet", port=listener.getsockname()[1]), closed


@pytest.mark.asyncio
@pytest.mark.parametrize("typed, output", [
    ("before", "logout\r\n"),
    ("after", "logout\r\n"),
    pytest.param("after", "Zürich ─ goodbye\r\n" * 6000, marks=pytest.mark.skipif(
        sys.platform == "win32", reason="Windows discards output that is unread when a connection resets")),
], ids=["before it closes", "after it closes", "after it closes, with more to read"])
async def test_telnet_device_that_closes_as_you_type_ends_the_session(tmp_path, monkeypatch, typed, output):
    host, closed = hanging_up_device(output.encode())
    worker = SessionWorker(host, tmp_path / "known_hosts")
    worker._loop = asyncio.get_running_loop()
    received = []
    worker.output.connect(received.append)
    session = asyncio.create_task(worker._session())
    try:
        await until(lambda: "".join(received) == "switch# ")
        if typed == "before":
            worker.send("exit\r\r\r")  # The device never reads the last two.
        else:
            write = worker._writer.write
            def write_and_wait(data):
                write(data)
                assert closed.wait(5)  # PiNT has not read the last output yet.
                time.sleep(0.05)
            monkeypatch.setattr(worker._writer, "write", write_and_wait)
            for keys in ("exit\r", "\r", "\r", "\r"):
                worker.send(keys)
        assert await asyncio.wait_for(session, 10) == "Session ended"
        assert "".join(received) == "switch# " + output
    finally:
        session.cancel()
        if worker._connection:
            worker._connection.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["quiet device", "nothing typed", "network"])
async def test_telnet_link_that_fails_is_still_a_lost_connection(tmp_path, monkeypatch, cause):
    monkeypatch.setattr(transport, "_PARTING_SECONDS", 0.3)
    host, _closed = hanging_up_device(b"", typed=b"go", reset=True)
    worker = SessionWorker(host, tmp_path / "known_hosts")
    worker._loop = asyncio.get_running_loop()
    worker._typed = time.monotonic() + 60  # On an earlier connection, which does not count.
    received = []
    worker.output.connect(received.append)
    session = asyncio.create_task(worker._session())
    try:
        await until(lambda: received)
        if cause == "quiet device":
            await asyncio.sleep(0.5)  # Such as one that restarted, or a firewall that forgot the connection.
            worker.send("go")
        elif cause == "nothing typed":
            worker._writer.write("go")  # Only PiNT's own replies were sent.
        else:
            worker.send("s")
            await asyncio.sleep(0.05)
            worker._writer.protocol.connection_lost(OSError(errno.ENETDOWN, "Network is down"))
        with pytest.raises(OSError, match="down" if cause == "network" else None):
            await asyncio.wait_for(session, 10)
    finally:
        session.cancel()
        if worker._connection:
            worker._connection.close()
