import asyncio
import contextlib
import ftplib
import os
import posixpath
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import asyncssh
import pytest
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler, ThrottledDTPHandler
from pyftpdlib.servers import FTPServer

from pint_terminal import transfers
from pint_terminal.models import Host
from pint_terminal.transport import LoginRefused, UnknownHostKey, trust_host_key
from pint_terminal.transfers import TransferClient, TransferCancelled, readable


def start_ftp_server(server):
    stop = threading.Event()
    def serve():
        try:
            while not stop.is_set():
                server.ioloop.loop(timeout=0.05, blocking=False)
        finally:
            server.close_all()
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return stop, thread


@contextlib.asynccontextmanager
async def sftp_server(tmp_path, kind=asyncssh.SFTPServer):
    """Serve tmp_path/server, giving a saved device that already trusts its key."""
    key = asyncssh.generate_private_key("ssh-ed25519")
    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            return False
    server = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[key],
                     sftp_factory=lambda channel: kind(channel, chroot=str(tmp_path / "server")))
    host = Host(name="SFTP", address="127.0.0.1", protocol="sftp", port=server.get_port())
    trust_host_key(host, tmp_path / "known_hosts", key.export_public_key().decode())
    try:
        yield host, tmp_path / "known_hosts"
    finally:
        server.close()
        await server.wait_closed()


def exercise_transfer(host, known, tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(bytes(range(256)) * 1000)
    progress = []
    with TransferClient(host, known) as client:
        client.mkdir("folder")
        assert client.remote_entry("folder/remote.bin") is None
        client.upload(source, "folder/remote.bin", lambda done, total: progress.append((done, total)))
        assert any(row["name"] == "folder" and row["is_dir"] for row in client.listdir("."))
        assert client.listdir("folder")[0]["size"] == source.stat().st_size
        assert client.listdir("folder")[0]["modified"] is not None
        assert client.remote_entry("folder/remote.bin")["size"] == source.stat().st_size
        with pytest.raises(FileExistsError):
            client.upload(source, "folder/remote.bin")
        with pytest.raises(IsADirectoryError):
            client.upload(source, "folder", overwrite=True)
        client.upload(source, "folder/remote.bin", overwrite=True)
        result = tmp_path / "download.bin"
        client.download("folder/remote.bin", result)
        assert result.read_bytes() == source.read_bytes()
        batch = tmp_path / "batch.bin"
        client.download("folder/remote.bin", batch, overwrite=False)
        assert batch.read_bytes() == source.read_bytes()
        batch.write_bytes(b"concurrent save")
        with pytest.raises(FileExistsError):
            client.download("folder/remote.bin", batch, overwrite=False)
        assert batch.read_bytes() == b"concurrent save"
        if sys.platform == "darwin":
            assert not result.stat().st_flags & stat.UF_HIDDEN
            # Simulate macOS marking the staging file hidden during download.
            def mark_hidden(_done, _total):
                partial, = tmp_path.glob(".pint-*/*.part")
                os.chflags(partial, stat.UF_HIDDEN | stat.UF_NODUMP)
            client.download("folder/remote.bin", result, mark_hidden)
            assert result.read_bytes() == source.read_bytes()
            assert result.stat().st_flags & stat.UF_NODUMP
            assert not result.stat().st_flags & stat.UF_HIDDEN
        with pytest.raises(Exception):
            client.download("missing.bin", result)
        assert result.read_bytes() == source.read_bytes()
        assert not list(tmp_path.rglob("*.part"))
        assert not list(tmp_path.glob(".pint-*"))
        assert progress[-1] == (source.stat().st_size, source.stat().st_size)
        client.delete("folder/remote.bin")
        client.delete("folder", is_dir=True)
        assert client.listdir(".") == []


@pytest.mark.parametrize("overwrite", [True, False])
@pytest.mark.parametrize("supported", [True, False])
def test_download_is_marked_where_the_disk_allows_it(tmp_path, monkeypatch, overwrite, supported):
    class FTP:
        def voidcmd(self, _command):
            pass
        def size(self, _name):
            return 4
        def retrbinary(self, _command, receive, blocksize):
            receive(b"data")

    def refuse(_path):
        raise OSError("This disk cannot hold the mark.")
    if not supported:
        monkeypatch.setattr(transfers, "mark_download", refuse)
    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")
    client._ftp = FTP()
    target = tmp_path / "install.command"
    client.download("install.command", target, overwrite=overwrite)
    assert target.read_bytes() == b"data" and list(tmp_path.iterdir()) == [target]
    if sys.platform == "darwin":
        names = subprocess.check_output(["/usr/bin/xattr", str(target)], text=True).split()
        assert ("com.apple.quarantine" in names) == supported
    elif sys.platform == "win32":
        assert Path(f"{target}:Zone.Identifier").exists() == supported


@pytest.mark.parametrize("filename", ["switch.cfg", ".profile", pytest.param("x" * 251 + ".cfg", id="255-characters")])
def test_download_staging_keeps_the_destination_name_and_private_file(tmp_path, filename):
    target = tmp_path / filename
    try:
        target.write_bytes(b"previous")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 206:
            pytest.skip("This system disallows paths longer than Windows MAX_PATH")
        raise

    class FTP:
        def voidcmd(self, _command):
            pass
        def size(self, _name):
            return 4
        def retrbinary(self, _command, receive, blocksize):
            receive(b"data")
            assert target.read_bytes() == b"previous"
            partial, = tmp_path.glob(".pint-*/*.part")
            assert not partial.name.startswith(".")
            if sys.platform == "darwin":
                os.chflags(partial, stat.UF_HIDDEN)

    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")
    client._ftp = FTP()
    client.download("remote.cfg", target)
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_bytes() == b"data"
    if sys.platform == "darwin":
        assert bool(target.stat().st_flags & stat.UF_HIDDEN) == filename.startswith(".")
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) & 0o077 == 0


@pytest.mark.parametrize("size", [8, 4, 2, 0, None])
def test_ftp_download_checks_the_expected_length(tmp_path, size):
    target = tmp_path / "backup.cfg"
    target.write_bytes(b"previous")

    class FTP:
        def voidcmd(self, _command):
            pass
        def size(self, _name):
            return size
        def retrbinary(self, _command, receive, blocksize):
            receive(b"da")
            receive(b"ta")
            return "226 Transfer complete"

    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")
    client._ftp = FTP()
    if size and size > 4:
        with pytest.raises(OSError, match="shorter"):
            client.download("remote.cfg", target)
        assert target.read_bytes() == b"previous"
    else:
        # Growth, exact size and unavailable size are all valid.
        client.download("remote.cfg", target)
        assert target.read_bytes() == b"data"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("server_type", ["modern", "older", "replies 450"])
def test_ftp_round_trip(tmp_path, server_type):
    root = tmp_path / "ftp"
    root.mkdir()
    authoriser = DummyAuthorizer()
    authoriser.add_user("tester", "password", str(root), perm="elradfmwMT")
    class Handler(FTPHandler):
        authorizer = authoriser
        def ftp_MLSD(self, path):
            if server_type == "older":
                self.respond("502 MLSD unavailable")
            else:
                super().ftp_MLSD(path)
        def ftp_SIZE(self, path):
            if server_type == "replies 450":
                self.respond("450 No size")
            else:
                super().ftp_SIZE(path)
        def respond(self, reply, **options):
            # Some servers use this code for a missing file, not only for a busy one.
            super().respond(reply.replace("550 ", "450 ", 1) if server_type == "replies 450" else reply, **options)
    server = FTPServer(("127.0.0.1", 0), Handler)
    stop, thread = start_ftp_server(server)
    host = Host(name="FTP", address="127.0.0.1", protocol="ftp", port=server.socket.getsockname()[1], username="tester", password="password")
    try:
        exercise_transfer(host, tmp_path / "known_hosts", tmp_path)
    finally:
        stop.set()
        thread.join(2)


@pytest.mark.asyncio
async def test_sftp_round_trip_and_unknown_key(tmp_path):
    root = tmp_path / "sftp"
    root.mkdir()
    key = asyncssh.generate_private_key("ssh-ed25519")
    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            return False
    server = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[key],
                    sftp_factory=lambda channel: asyncssh.SFTPServer(channel, chroot=str(root)))
    host = Host(name="SFTP", address="127.0.0.1", protocol="sftp", port=server.get_port())
    known = tmp_path / "known_hosts"
    def unknown():
        with pytest.raises(UnknownHostKey):
            with TransferClient(host, known):
                pass
    try:
        await asyncio.to_thread(unknown)
        trust_host_key(host, known, key.export_public_key().decode())
        await asyncio.to_thread(exercise_transfer, host, known, tmp_path)
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize("answer, reason", [
    (b"530 Login incorrect.\r\n", "530 Login incorrect"), (b"", "The connection was closed")])
def test_refused_ftp_login_is_reported_as_one(tmp_path, answer, reason):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        def device():
            connection, _address = listener.accept()
            with connection, connection.makefile("rb") as commands:
                for reply in (b"220 Ready\r\n", b"331 Password required\r\n", answer):
                    connection.sendall(reply)
                    if reply != answer:
                        commands.readline()
        thread = threading.Thread(target=device, daemon=True)
        thread.start()
        host = Host(name="FTP", address="127.0.0.1", protocol="ftp", port=listener.getsockname()[1],
                    username="tester", password="wrong")
        with pytest.raises(LoginRefused, match=reason):
            with TransferClient(host, tmp_path / "known"):
                pass
        thread.join(2)


@pytest.mark.asyncio
@pytest.mark.parametrize("direction", ["upload", "download"])
async def test_cancel_between_sftp_operations_stops_the_next_one(tmp_path, direction):
    (tmp_path / "server").mkdir()
    (tmp_path / "server" / "remote.bin").write_bytes(b"remote")
    (tmp_path / "local.bin").write_bytes(b"local")
    async with sftp_server(tmp_path) as (host, known):
        def work():
            with TransferClient(host, known) as client:
                client.cancel()
                if direction == "upload":
                    client.upload(tmp_path / "local.bin", "new.bin")
                else:
                    client.download("remote.bin", tmp_path / "new.bin")
        with pytest.raises(TransferCancelled):
            await asyncio.to_thread(work)
    assert not (tmp_path / "new.bin").exists() and not (tmp_path / "server" / "new.bin").exists()


def test_destination_permission_errors_are_not_treated_as_missing(tmp_path):
    class FTP:
        def mlsd(self, _path):
            raise ftplib.error_perm("550 Permission denied")
    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")
    client._ftp = FTP()
    with pytest.raises(ftplib.error_perm, match="Permission denied"):
        client.remote_entry("restricted/file.bin")


@pytest.mark.parametrize("kind", ["file", "dir", "uncertain", "link"])
def test_ftp_checks_case_aliases_without_assuming_case_sensitive_names(tmp_path, kind):
    class FTP:
        def mlsd(self, _path):
            return [("FILE.BIN", {"type": "OS.unix=slink" if kind == "link" else "file", "size": "3"})]
        def voidcmd(self, _command):
            return "200 OK"
        def size(self, _path):
            if kind in ("file", "link"):
                return 3
            raise ftplib.error_perm("550 Unavailable")
        def pwd(self):
            return "/"
        def cwd(self, path):
            if kind != "dir":
                raise ftplib.error_perm("550 Unavailable")
    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")
    client._ftp = FTP()
    if kind == "uncertain":
        with pytest.raises(FileExistsError, match="letter case"):
            client.remote_entry("file.bin")
    else:
        entry = client.remote_entry("file.bin")
        assert entry["is_dir"] == (kind == "dir")
        assert bool(entry.get("is_link")) == (kind == "link")


@pytest.mark.asyncio
async def test_sftp_exclusive_upload_preserves_file_created_after_check(tmp_path, monkeypatch):
    root = tmp_path / "sftp-race"
    root.mkdir()
    existing = root / "remote.bin"
    existing.write_bytes(b"keep this file")
    source = tmp_path / "source.bin"
    source.write_bytes(b"replacement")
    key = asyncssh.generate_private_key("ssh-ed25519")
    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            return False
    server = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[key],
                    sftp_factory=lambda channel: asyncssh.SFTPServer(channel, chroot=str(root)))
    host = Host(name="SFTP", address="127.0.0.1", protocol="sftp", port=server.get_port())
    known = tmp_path / "known_hosts"
    trust_host_key(host, known, key.export_public_key().decode())
    def upload():
        with TransferClient(host, known) as client:
            monkeypatch.setattr(client, "remote_entry", lambda _path: None)
            with pytest.raises(asyncssh.SFTPError):
                client.upload(source, "remote.bin")
    try:
        await asyncio.to_thread(upload)
        assert existing.read_bytes() == b"keep this file"
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("interruption", ["cancel", "timeout"])
async def test_interrupted_sftp_download_preserves_existing_file(tmp_path, interruption, monkeypatch):
    root = tmp_path / "server"
    root.mkdir()
    (root / "remote.bin").write_bytes(b"replacement" * 1000)
    local = tmp_path / "local.bin"
    local.write_bytes(b"keep existing file")
    partial_handles = []
    real_open, real_unlink = tempfile.NamedTemporaryFile, os.unlink
    def track_open(*args, **kwargs):
        file = real_open(*args, **kwargs)
        if file.name.endswith(".part"):
            partial_handles.append(file)
        return file
    def unlink_closed_file(path, *args, **kwargs):
        name = Path(os.fsdecode(path)).name
        assert all(file.closed for file in partial_handles if Path(file.name).name == name), "Temporary download file must be closed before deletion"
        return real_unlink(path, *args, **kwargs)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", track_open)
    monkeypatch.setattr(os, "unlink", unlink_closed_file)
    key = asyncssh.generate_private_key("ssh-ed25519")
    reading, release = asyncio.Event(), asyncio.Event()
    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            return False
    class SlowSFTP(asyncssh.SFTPServer):
        async def read(self, file_obj, offset, size):
            reading.set()
            await release.wait()
            return super().read(file_obj, offset, size)
    server = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[key],
                     sftp_factory=lambda channel: SlowSFTP(channel, chroot=str(root)))
    host = Host(name="SFTP", address="127.0.0.1", protocol="sftp", port=server.get_port())
    known = tmp_path / "known_hosts"
    trust_host_key(host, known, key.export_public_key().decode())
    holder = {}
    def download():
        with TransferClient(host, known) as client:
            holder["client"] = client
            if interruption == "timeout":
                client.timeout = 0.1
            client.download("remote.bin", local)
    task = asyncio.create_task(asyncio.to_thread(download))
    try:
        await asyncio.wait_for(reading.wait(), 5)
        if interruption == "cancel":
            holder["client"].cancel()
        with pytest.raises(TransferCancelled if interruption == "cancel" else TimeoutError):
            await asyncio.wait_for(asyncio.shield(task), 5)
        assert local.read_bytes() == b"keep existing file"
        assert partial_handles and all(file.closed for file in partial_handles)
        assert not list(tmp_path.rglob("*.part"))
        assert not list(tmp_path.glob(".pint-*"))
    finally:
        release.set()
        if "client" in holder:
            holder["client"].cancel()
        await asyncio.gather(task, return_exceptions=True)
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_sftp_timeout_measures_stalls_rather_than_total_time(tmp_path):
    root = tmp_path / "server"
    root.mkdir()
    content = os.urandom(256 * 1024 * 8)
    (root / "firmware.bin").write_bytes(content)
    key = asyncssh.generate_private_key("ssh-ed25519")
    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            return False
    class SteadySFTP(asyncssh.SFTPServer):
        async def read(self, file_obj, offset, size):
            await asyncio.sleep(0.2)
            return super().read(file_obj, offset, size)
        async def write(self, file_obj, offset, data):
            await asyncio.sleep(0.2)
            return super().write(file_obj, offset, data)
    server = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[key],
                     sftp_factory=lambda channel: SteadySFTP(channel, chroot=str(root)))
    host = Host(name="SFTP", address="127.0.0.1", protocol="sftp", port=server.get_port())
    known = tmp_path / "known_hosts"
    trust_host_key(host, known, key.export_public_key().decode())
    def transfer():
        durations = []
        with TransferClient(host, known) as client:
            client.timeout = 1
            for operation in (lambda: client.download("firmware.bin", tmp_path / "copy.bin"),
                              lambda: client.upload(tmp_path / "copy.bin", "uploaded.bin")):
                started = time.monotonic()
                operation()
                durations.append(time.monotonic() - started)
        return durations
    try:
        durations = await asyncio.wait_for(asyncio.to_thread(transfer), 30)
    finally:
        server.close()
        await server.wait_closed()
    assert min(durations) > 1, durations
    assert (root / "uploaded.bin").read_bytes() == content


def test_sftp_connection_timeout_is_not_reported_as_a_stall(tmp_path, monkeypatch):
    async def unanswered(*_args):
        raise TimeoutError
    monkeypatch.setattr("pint_terminal.transfers.connect_ssh", unanswered)
    with pytest.raises(TimeoutError, match="^The connection timed out.$"):
        with TransferClient(Host(name="SFTP", address="192.0.2.1", protocol="sftp"), tmp_path / "known"):
            pass


@pytest.mark.asyncio
async def test_sftp_linked_folders_can_be_opened(tmp_path):
    root = tmp_path / "server"
    (root / "folder").mkdir(parents=True)
    (root / "folder" / "inside.cfg").write_text("inside")
    (root / "image.bin").write_bytes(b"x" * 500)
    try:
        for name, target in (("to-folder", "folder"), ("to-file", "image.bin"), ("broken", "missing"), ("loop", "loop")):
            (root / name).symlink_to(target)
    except OSError:
        pytest.skip("Symlinks unavailable on this platform")
    key = asyncssh.generate_private_key("ssh-ed25519")
    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            return False
    server = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[key],
                     sftp_factory=lambda channel: asyncssh.SFTPServer(channel, chroot=str(root)))
    host = Host(name="SFTP", address="127.0.0.1", protocol="sftp", port=server.get_port())
    known = tmp_path / "known_hosts"
    trust_host_key(host, known, key.export_public_key().decode())
    def browse():
        with TransferClient(host, known) as client:
            return client.listdir("."), client.listdir("./to-folder")
    try:
        entries, inside = await asyncio.wait_for(asyncio.to_thread(browse), 10)
    finally:
        server.close()
        await server.wait_closed()
    folders = {entry["name"]: entry["is_dir"] for entry in entries}
    assert folders == {"folder": True, "to-folder": True, "image.bin": False, "to-file": False, "broken": False, "loop": False}
    assert next(entry["size"] for entry in entries if entry["name"] == "to-file") == 500
    assert [entry["name"] for entry in inside] == ["inside.cfg"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stuck", [False, True])
async def test_sftp_listing_waits_only_while_links_are_answered(tmp_path, stuck):
    root = tmp_path / "server"
    (root / "folder").mkdir(parents=True)
    links = [f"link-{number}" for number in range(40)]
    try:
        for name in links:
            (root / name).symlink_to("folder")
    except OSError:
        pytest.skip("Symlinks unavailable on this platform")
    class Slow(asyncssh.SFTPServer):
        # Requests are answered in turn, so a stuck link also holds up the rest.
        async def stat(self, path):
            if stuck and path.endswith(b"link-20"):
                await asyncio.Event().wait()
            await asyncio.sleep(0.05)
            return super().stat(path)
    def browse():
        with TransferClient(host, known) as client:
            client.timeout, client.link_timeout = 1.5, 1
            return client.listdir(".")
    async with sftp_server(tmp_path, Slow) as (host, known):
        entries = {entry["name"]: entry for entry in await asyncio.wait_for(asyncio.to_thread(browse), 15)}
    assert set(entries) == {"folder", *links}
    if stuck:
        assert entries["link-20"]["is_link"] and not entries["link-20"]["is_dir"]
    else:
        assert all(entry["is_dir"] and not entry["is_link"] for entry in entries.values())


def test_ftp_links_are_listed_without_being_opened(tmp_path):
    class FTP:
        def mlsd(self, _path):
            return [("busy", {"type": "OS.unix=slink:/target"}), ("logs", {"type": "Dir"}), ("a.cfg", {"type": "file"})]
        def pwd(self):
            return "/"
        def cwd(self, _path):
            raise ftplib.error_temp("450 Device busy")
    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")
    client._ftp = FTP()
    assert [(entry["name"], entry["is_dir"], entry["is_link"]) for entry in client.listdir("/data")] == [
        ("logs", True, False), ("a.cfg", False, False), ("busy", False, True)]


def test_older_ftp_listing_survives_an_entry_the_server_cannot_check(tmp_path):
    class FTP:
        def mlsd(self, _path):
            raise ftplib.error_perm("502 Not supported")
        def nlst(self):
            return ["busy", "logs"]
        def pwd(self):
            return "/data"
        def cwd(self, path):
            if path == "busy":
                raise ftplib.error_temp("450 Device busy")
        def voidcmd(self, _command):
            pass
        size = sendcmd = lambda self, _path: self.cwd("busy")
    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")
    client._ftp = FTP()
    assert [(entry["name"], entry["is_dir"]) for entry in client.listdir("/data")] == [("logs", True), ("busy", False)]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["grows", "has no size", "becomes shorter"])
async def test_sftp_download_of_a_file_that(tmp_path, change):
    (tmp_path / "server").mkdir()
    log = tmp_path / "server" / "live.log"
    content = os.urandom(600_000)
    log.write_bytes(content)
    class Live(asyncssh.SFTPServer):
        def fstat(self, file_obj):
            attrs = asyncssh.SFTPAttrs.from_local(super().fstat(file_obj))
            if change != "grows":
                attrs.size = 0 if change == "has no size" else attrs.size + 1
            return attrs
        def read(self, file_obj, offset, size):
            if change == "grows" and log.stat().st_size < 700_000:
                with log.open("ab") as file:
                    file.write(b"another line\n" * 1000)
            return super().read(file_obj, offset, size)
    saved = tmp_path / "saved.log"
    def download():
        with TransferClient(host, known) as client:
            client.download("live.log", saved)
    async with sftp_server(tmp_path, Live) as (host, known):
        if change == "becomes shorter":
            with pytest.raises(OSError, match="became shorter"):
                await asyncio.wait_for(asyncio.to_thread(download), 15)
            assert not saved.exists()
        else:
            await asyncio.wait_for(asyncio.to_thread(download), 15)
            assert saved.read_bytes() == content


@pytest.mark.asyncio
@pytest.mark.parametrize("service", ["ftp", "older ftp", "sftp"])
async def test_names_that_are_not_utf8_can_be_used(tmp_path, service):
    root = tmp_path / "server"
    (root / "Réseau").mkdir(parents=True)
    (root / "mémo.txt").write_bytes(b"original")
    copy = tmp_path / "copy.txt"
    def exercise():
        with TransferClient(host, known) as client:
            folder, memo = entries = client.listdir(".")
            assert [readable(entry["name"]) for entry in entries] == ["Réseau", "mémo.txt"]
            assert memo["name"] != "mémo.txt" and folder["is_dir"] and memo["size"] == 8
            client.download(memo["name"], copy)
            assert copy.read_bytes() == b"original"
            copy.write_bytes(b"replaced")
            client.upload(copy, memo["name"], overwrite=True)
            client.upload(copy, posixpath.join(folder["name"], "new.txt"))
            assert [entry["name"] for entry in client.listdir(folder["name"])] == ["new.txt"]
    if service == "sftp":
        class Latin(asyncssh.SFTPServer):
            def map_path(self, path):
                return super().map_path(path.decode("latin-1").encode())
            async def scandir(self, path):
                async for entry in super().scandir(path):
                    entry.filename = entry.filename.decode().encode("latin-1")
                    yield entry
        async with sftp_server(tmp_path, Latin) as (host, known):
            await asyncio.wait_for(asyncio.to_thread(exercise), 15)
    else:
        authoriser = DummyAuthorizer()
        authoriser.add_user("tester", "password", str(root), perm="elradfmwMT")
        class Handler(FTPHandler):
            authorizer, banner, encoding = authoriser, "Prêt", "latin-1"
            proto_cmds = {name: command for name, command in FTPHandler.proto_cmds.items()
                          if name != "MLSD" or service == "ftp"}
        server = FTPServer(("127.0.0.1", 0), Handler)
        stop, thread = start_ftp_server(server)
        host = Host(name="FTP", address="127.0.0.1", protocol="ftp", port=server.socket.getsockname()[1],
                    username="tester", password="password")
        known = tmp_path / "known_hosts"
        try:
            exercise()
        finally:
            stop.set()
            thread.join(2)
    assert (root / "mémo.txt").read_bytes() == (root / "Réseau" / "new.txt").read_bytes() == b"replaced"


def test_cancel_before_installing_a_finished_download_keeps_the_old_file(tmp_path, monkeypatch):
    target = tmp_path / "backup.cfg"
    target.write_bytes(b"previous")
    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")

    class FTP:
        data_socket = sock = None

    def receive(_remote, destination, _progress):
        destination.write(b"new")
        # The worker has received the data. Cancel arrives before the local commit.
        client.cancel()

    client._ftp = FTP()
    monkeypatch.setattr(client, "_download_ftp", receive)
    with pytest.raises(TransferCancelled):
        client.download("remote.cfg", target)
    assert target.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [target]


def test_cancel_ftp_download_preserves_existing_file(tmp_path):
    root = tmp_path / "server"
    root.mkdir()
    (root / "remote.bin").write_bytes(b"replacement" * 100000)
    local = tmp_path / "local.bin"
    local.write_bytes(b"keep existing file")
    authoriser = DummyAuthorizer()
    authoriser.add_user("tester", "password", str(root), perm="elr")
    class SlowData(ThrottledDTPHandler):
        write_limit = 4096
    class Handler(FTPHandler):
        authorizer = authoriser
        dtp_handler = SlowData
    server = FTPServer(("127.0.0.1", 0), Handler)
    stop, server_thread = start_ftp_server(server)
    host = Host(name="FTP", address="127.0.0.1", protocol="ftp", port=server.socket.getsockname()[1], username="tester", password="password")
    reading = threading.Event()
    errors, holder = [], {}
    def download():
        try:
            with TransferClient(host, tmp_path / "known_hosts") as client:
                holder["client"] = client
                client.download("remote.bin", local, lambda *_: reading.set())
        except Exception as error:
            errors.append(error)
    download_thread = threading.Thread(target=download, daemon=True)
    download_thread.start()
    try:
        assert reading.wait(5), "FTP download did not start"
        holder["client"].cancel()
        download_thread.join(5)
        assert not download_thread.is_alive(), "FTP cancellation did not unblock the transfer"
        assert errors, "Cancelled download unexpectedly completed"
        assert local.read_bytes() == b"keep existing file"
        assert not list(tmp_path.rglob("*.part"))
        assert not list(tmp_path.glob(".pint-*"))
    finally:
        if "client" in holder:
            holder["client"].cancel()
        stop.set()
        server_thread.join(2)
        download_thread.join(2)
