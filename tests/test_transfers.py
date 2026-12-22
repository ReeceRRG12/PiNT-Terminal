import asyncio
import ftplib
import os
import stat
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

from pint_terminal.models import Host
from pint_terminal.transport import UnknownHostKey, trust_host_key
from pint_terminal.transfers import TransferClient, TransferCancelled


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


@pytest.mark.parametrize("legacy", [False, True])
def test_ftp_round_trip(tmp_path, legacy):
    root = tmp_path / "ftp"
    root.mkdir()
    authoriser = DummyAuthorizer()
    authoriser.add_user("tester", "password", str(root), perm="elradfmwMT")
    class Handler(FTPHandler):
        authorizer = authoriser
        def ftp_MLSD(self, path):
            if legacy:
                self.respond("502 MLSD unavailable")
            else:
                super().ftp_MLSD(path)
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


def test_ftp_linked_folders_can_be_opened(tmp_path):
    visited = []
    class FTP:
        def mlsd(self, _path):
            return [(name, {"type": "OS.unix=slink:/target"}) for name in ("folder", "file")]
        def pwd(self):
            return "/start"
        def cwd(self, path):
            visited.append(path)
            if path == "/data/file":
                raise ftplib.error_perm("550 Not a directory")
    client = TransferClient(Host(name="FTP", address="127.0.0.1", protocol="ftp"), tmp_path / "known")
    client._ftp = FTP()
    assert {entry["name"]: entry["is_dir"] for entry in client.listdir("/data")} == {"folder": True, "file": False}
    assert visited == ["/data/folder", "/start", "/data/file"]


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
