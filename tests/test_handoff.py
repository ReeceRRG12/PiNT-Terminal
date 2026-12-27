"""Exercise discovery and the local socket without touching the user's receivers."""

import os
from pathlib import Path
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QProcess
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pint_terminal import handoff
from pint_terminal.handoff import ConnectRequest, Handoff


@pytest.fixture
def listen(monkeypatch):
    app = QApplication.instance() or QApplication([])
    servers = []

    def start(request=None):
        server = Handoff()
        servers.append(server)
        received = []
        server.received.connect(received.append)
        assert not server.start(request)
        assert server.isListening()
        assert server.socketOptions() == QLocalServer.UserAccessOption
        return server, received

    # The default macOS temporary path can exceed the Unix socket name limit.
    with tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None) as folder:
        monkeypatch.setattr(handoff, "_directory", lambda: Path(folder))
        yield start
        for server in servers:
            server.close()
        app.processEvents()


def wait_until(condition, timeout=4):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "Local handoff timed out"
        QTest.qWait(5)


# A separate interpreter exercises real lock ownership and synchronous forwarding.
PEER = """
import os, sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QTimer
from pint_terminal import handoff

app = QCoreApplication([])
handoff._directory = lambda: Path(sys.argv[1])
server = handoff.Handoff()
if sys.argv[2] == "abandon":
    assert not server.start(None)
    os._exit(0)  # Leave the marker and socket as a crashed app would.

received = []
server.received.connect(received.append)
server.received.connect(lambda _: QTimer.singleShot(20, app.quit))
request = handoff.ConnectRequest("ssh", sys.argv[2])
if server.start(request):
    assert not server.isListening()
    print("forwarded", request.address)
else:
    QTimer.singleShot(6000, app.quit)
    app.exec()
    assert len(received) == 1
    print("received", received[0].address)
server.close()
"""


def launch_peers(*addresses):
    peers = []
    try:
        for address in addresses:
            process = QProcess()
            peers.append(process)
            process.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
            process.start(sys.executable, ["-B", "-c", PEER, str(handoff._directory()), address])
        wait_until(lambda: all(p.state() == QProcess.NotRunning for p in peers), timeout=15)
        for process in peers:
            assert process.error() != QProcess.FailedToStart, process.errorString()
            assert process.exitCode() == 0, bytes(process.readAllStandardError())
        return [bytes(p.readAllStandardOutput()).decode().strip() for p in peers]
    finally:
        for process in peers:
            if process.state() != QProcess.NotRunning:
                process.kill()
                process.waitForFinished(2000)


def test_normal_copies_keep_separate_listeners_and_successor_takes_over(listen):
    first, first_requests = listen()
    second, second_requests = listen()
    assert first.serverName() != second.serverName()
    assert launch_peers("192.0.2.10") == ["forwarded 192.0.2.10"]
    assert first_requests == [ConnectRequest("ssh", "192.0.2.10")]
    assert not second_requests
    first.close()
    assert launch_peers("fe80::1%en0") == ["forwarded fe80::1%en0"]
    assert second_requests == [ConnectRequest("ssh", "fe80::1%en0")]
    second.close()
    assert not list(handoff._directory().glob("*.receiver"))


def test_two_cold_requests_start_one_listener_and_forward_once(listen):
    results = launch_peers("192.0.2.1", "192.0.2.2")
    assert results in (["forwarded 192.0.2.1", "received 192.0.2.1"],
                       ["received 192.0.2.2", "forwarded 192.0.2.2"])


def test_cold_request_recovers_after_previous_process_died(listen):
    launch_peers("abandon")
    stale, = handoff._directory().glob("*.receiver")
    server, received = listen(ConnectRequest("telnet", "192.0.2.10"))
    assert not stale.exists()
    assert not received
    if sys.platform != "win32":
        assert not stale.with_suffix("").exists()
    assert server.isListening()


def client_for(server):
    client = QLocalSocket()
    client.connectToServer(server.serverName())
    wait_until(lambda: client.state() == QLocalSocket.ConnectedState)
    return client


def test_split_request_waits_for_newline_and_acknowledges_once(listen):
    server, received = listen()
    client = client_for(server)
    client.write(b"telnet 2001:db8::1")
    wait_until(lambda: any(c.bytesAvailable() for c in server._clients))
    assert not received and not client.bytesAvailable()
    client.write(b"\n")
    wait_until(lambda: client.state() == QLocalSocket.UnconnectedState)
    assert bytes(client.readAll()) == b"+"
    assert received == [ConnectRequest("telnet", "2001:db8::1")]


@pytest.mark.parametrize("message", [
    b"ftp 192.0.2.1\n", b"ssh switch.example\n", b"ssh root@192.0.2.1\n",
    b"ssh 192.0.2.1 --demo\n", b"ssh 192.0.2.1\r\n", b"ssh 192.0.2.1\x00\n",
    b"ssh 192.0.2.1%en0\n", b"ssh fe80::1%a%b\n", b"ssh fe80::1%\xff\n",
    b"ssh 192.0.2.1\ntelnet 192.0.2.2\n", b"ssh " + b"x" * 4096,
])
def test_invalid_socket_input_gets_no_acknowledgement_or_request(listen, message):
    server, received = listen()
    client = client_for(server)
    client.write(message)
    wait_until(lambda: client.state() == QLocalSocket.UnconnectedState)
    assert not client.bytesAvailable()
    assert not received


def test_idle_clients_are_bounded_and_expire_without_delivery(listen):
    server, received = listen()
    idle = [client_for(server) for _ in range(8)]
    wait_until(lambda: len(server._clients) == 8)
    extra = QLocalSocket()
    extra.connectToServer(server.serverName())
    wait_until(lambda: extra.state() == QLocalSocket.UnconnectedState)
    assert all(c.state() == QLocalSocket.ConnectedState for c in idle)
    wait_until(lambda: not server._clients)
    assert not received
