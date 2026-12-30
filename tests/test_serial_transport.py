"""Serial transport checks using only simulated adapters."""

import asyncio
import os
import sys
from unittest.mock import Mock, call

import pytest
import serial

from pint_terminal import transport
from pint_terminal.models import Host
from pint_terminal.transport import SessionWorker


pytestmark = pytest.mark.asyncio


@pytest.fixture
def console(tmp_path, monkeypatch):
    host = Host(name="Console", protocol="serial", address="COM12", auto_reconnect=False)
    worker = SessionWorker(host, tmp_path / "known_hosts")
    lookup = Mock(return_value=host.address)
    opener = Mock()
    monkeypatch.setattr(transport, "require_serial_port", lookup)
    monkeypatch.setattr(serial, "Serial", opener)
    return worker, lookup, opener


async def run_worker(worker):
    worker._loop = asyncio.get_running_loop()
    worker._task = asyncio.create_task(worker._run_sessions())
    await asyncio.wait_for(worker._task, 2)
    assert worker._writer is None


@pytest.mark.parametrize("flow", ["none", "rtscts", "xonxoff"])
async def test_serial_line_settings_idle_reads_and_partial_writes(console, monkeypatch, flow):
    worker, lookup, opener = console
    worker.host.baud_rate = 115200
    worker.host.data_bits = 7
    worker.host.parity = "E"
    worker.host.stop_bits = 2
    worker.host.flow_control = flow
    worker.host.auto_reconnect = True  # Even a stale setting must not reopen a reassigned port.
    port = opener.return_value
    monkeypatch.setattr(transport, "_port_ready", lambda _port: True)
    port.read.side_effect = [
        b"", b"\xe2", b"\x82\xac# ", b"\r\n", b"\x1b[0m", b"\xff", b"\xe2",
        serial.SerialException("Adapter removed"),
    ]
    port.reset_output_buffer.side_effect = OSError("Already removed")
    sent = bytearray()

    def write(chunk):
        sent.extend(chunk[:2])
        return len(chunk[:2])

    port.write.side_effect = write
    output = []

    def receive(text):
        output.append(text)
        if text == "€# ":
            assert not sent
            worker.resize(120, 35)
            worker.send("é\r\x03\x1b[A")

    worker.output.connect(receive)
    worker.send("discard before opening")
    await run_worker(worker)
    worker.send("discard after removal")
    lookup.assert_called_once_with("COM12")
    opener.assert_called_once_with(
        port="COM12", baudrate=115200, bytesize=7, parity="E", stopbits=2, exclusive=True,
        rtscts=flow == "rtscts", xonxoff=flow == "xonxoff", timeout=0,
        write_timeout=0.5 if flow == "none" else 0)
    assert "".join(output) == "€# \r\n\x1b[0m��"
    assert sent == "é\r\x03\x1b[A".encode()
    assert "Adapter removed" in worker._final_status
    port.close.assert_called_once()


async def test_manual_reconnect_discards_unsent_input_and_rechecks_port(console, monkeypatch):
    worker, lookup, opener = console
    monkeypatch.setattr(worker, "isRunning", lambda: True)
    first, second = Mock(), Mock()
    opener.side_effect = [first, second]
    first.read.return_value = b"First"
    second.read.side_effect = [b"Second", serial.SerialException("Adapter removed")]
    worker.output.connect(lambda text: worker.send("old\r" if text == "First" else "new\r"))

    def reconnect_after_one_byte(chunk):
        worker.reconnect()
        return 1

    first.write.side_effect = reconnect_after_one_byte
    second.write.return_value = 4
    await run_worker(worker)
    assert lookup.call_args_list == [call("COM12"), call("COM12")]
    first.write.assert_called_once_with(b"old\r")
    first.reset_output_buffer.assert_called_once()
    first.close.assert_called_once()
    second.write.assert_called_once_with(b"new\r")
    second.close.assert_called_once()


async def test_idle_disconnect_closes_without_writing(console):
    worker, _, opener = console
    port = opener.return_value
    port.read.return_value = b""
    worker.status.connect(lambda status: worker.disconnect() if status == "Connected" else None)
    await run_worker(worker)
    assert worker._final_status == "Disconnected"
    port.write.assert_not_called()
    port.close.assert_called_once()


async def test_immediate_reconnect_waits_for_disconnect_to_finish(console, monkeypatch):
    worker, _, opener = console
    start = Mock()
    monkeypatch.setattr(worker, "start", start)
    monkeypatch.setattr(worker, "isRunning", lambda: True)

    def disconnect_then_retry(status):
        if status == "Connected":
            worker.disconnect()
            worker.reconnect()

    worker.status.connect(disconnect_then_retry)
    await run_worker(worker)
    opener.return_value.close.assert_called_once()
    start.assert_not_called()
    # A delayed notification from an earlier run cannot consume our retry.
    worker._restart_after_finish()
    start.assert_not_called()
    assert worker._stop.is_set()
    monkeypatch.setattr(worker, "isRunning", lambda: False)
    worker._restart_after_finish()
    start.assert_called_once()
    assert not worker._stop.is_set()


async def test_missing_or_busy_port_never_falls_back(console):
    worker, lookup, opener = console
    lookup.side_effect = ValueError("Missing adapter")
    await run_worker(worker)
    assert "Missing adapter" in worker._final_status
    opener.assert_not_called()
    lookup.side_effect = None
    opener.side_effect = serial.SerialException("Access denied")
    await run_worker(worker)
    assert "COM12" in worker._final_status and "Access denied" in worker._final_status
    opener.assert_called_once()


@pytest.mark.parametrize("result", [0, serial.SerialTimeoutException("Write timeout")])
async def test_failed_write_stops_without_retry(console, result):
    worker, _, opener = console
    port = opener.return_value
    port.read.return_value = b"Ready"
    port.write.side_effect = [result]
    worker.output.connect(lambda _: worker.send("show\r"))
    await run_worker(worker)
    assert "write time" in worker._final_status.lower()
    port.write.assert_called_once_with(b"show\r")
    port.close.assert_called_once()


async def test_oversized_paste_stops_before_sending_a_partial_command(console, monkeypatch):
    worker, _, opener = console
    monkeypatch.setattr(transport._SerialWriter, "_LIMIT", 8)
    port = opener.return_value
    port.read.return_value = b"Ready"
    worker.output.connect(lambda _: worker.send("é" * 5))
    await run_worker(worker)
    assert "input buffer full" in worker._final_status
    port.write.assert_not_called()
    port.close.assert_called_once()


@pytest.mark.parametrize("flow", ["rtscts", "xonxoff"])
async def test_flow_control_waits_for_a_paused_device(console, monkeypatch, flow):
    worker, _, opener = console
    worker.host.flow_control = flow
    port = opener.return_value
    port.read.return_value = b""
    checks, sent = [], bytearray()

    def ready(_port):
        checks.append(len(sent))
        return len(checks) > 40  # Longer than the 0.5 second limit used without flow control.

    def write(chunk):
        # A driver can take part of a block, or nothing at all.
        taken = chunk[:(len(checks) % 3) * 4]
        sent.extend(taken)
        if len(sent) == len(command):
            worker.disconnect()
        return len(taken)

    command = b"switchport access vlan 12\rswitchport mode access\r"
    monkeypatch.setattr(transport, "_port_ready", ready)
    port.write.side_effect = write
    worker.status.connect(lambda status: worker.send(command.decode()) if status == "Connected" else None)
    await run_worker(worker)
    assert checks[:40] == [0] * 40
    assert sent == command
    assert worker._final_status == "Disconnected"


async def test_paused_device_can_still_be_read_and_disconnected(console, monkeypatch):
    worker, _, opener = console
    worker.host.flow_control = "xonxoff"
    port = opener.return_value
    port.read.side_effect = [b"", b"Busy, please wait"] + [b""] * 1000
    monkeypatch.setattr(transport, "_port_ready", lambda _port: False)
    worker.status.connect(lambda status: worker.send("show\r") if status == "Connected" else None)
    output = []

    def receive(text):
        output.append(text)
        worker.disconnect()

    worker.output.connect(receive)
    await run_worker(worker)
    assert output == ["Busy, please wait"]
    port.write.assert_not_called()
    port.reset_output_buffer.assert_called_once()
    port.close.assert_called_once()


@pytest.mark.parametrize("waiting, ready", [(12, False), (0, True)])
async def test_windows_port_is_ready_once_the_last_block_has_gone(monkeypatch, waiting, ready):
    monkeypatch.setattr(transport.os, "name", "nt")
    try:
        assert transport._port_ready(Mock(out_waiting=waiting)) is ready
    finally:
        monkeypatch.undo()


@pytest.mark.skipif(sys.platform == "win32", reason="Uses a POSIX pseudo-terminal")
async def test_long_paste_survives_a_device_that_stops_reading(tmp_path, monkeypatch):
    # A pseudo-terminal stands in for the adapter. Its buffer fills when the far end stops reading.
    device, port = os.openpty()
    os.set_blocking(device, False)
    name = os.ttyname(port)
    monkeypatch.setattr(transport, "require_serial_port", lambda _address: name)
    host = Host(name="Console", protocol="serial", address=name, flow_control="xonxoff", auto_reconnect=False)
    worker = SessionWorker(host, tmp_path / "known_hosts")
    worker._loop = asyncio.get_running_loop()
    paste = "".join(f"interface Gi1/0/{number}\r switchport access vlan 12\r" for number in range(200))
    worker.status.connect(lambda status: worker.send(paste) if status == "Connected" else None)
    worker._task = asyncio.create_task(worker._run_sessions())
    received = bytearray()

    async def drain(count):
        while len(received) < count:
            assert not worker._task.done(), worker._final_status
            try:
                received.extend(os.read(device, 512))
            except BlockingIOError:
                await asyncio.sleep(0.005)
    try:
        await asyncio.wait_for(drain(512), 5)
        await asyncio.sleep(1.2)
        await asyncio.wait_for(drain(len(paste)), 10)
        assert received == paste.encode()
        assert not worker._task.done(), worker._final_status
    finally:
        worker.disconnect()
        await asyncio.wait_for(worker._task, 5)
        os.close(port)
        os.close(device)
