"""Blocking FTP/SFTP client intended for a background worker, never the UI thread."""
from __future__ import annotations

import asyncio
import ftplib
import os
import posixpath
import socket
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import asyncssh

from .transport import UnknownHostKey, ChangedHostKey, connect_ssh, error_text


class TransferCancelled(RuntimeError):
    pass


class _FTP(ftplib.FTP):
    data_socket = None

    def ntransfercmd(self, command, rest=None):
        connection, size = super().ntransfercmd(command, rest)
        self.data_socket = connection
        return connection, size


class TransferClient:
    def __init__(self, host, known_hosts_path):
        self.host, self.known_hosts_path = host, Path(known_hosts_path)
        self._ftp = self._ssh = self._sftp = self._loop = None
        self.timeout = 120
        self._deadline = None
        self._active_task = None
        self._cancelled = False
        self._cancel_tasks = []

    def __enter__(self):
        self._cancelled = False
        try:
            if self.host.protocol.lower() == "ftp":
                self._ftp = _FTP(timeout=30)
                self._ftp.connect(self.host.address, int(self.host.port))
                self._ftp.login(self.host.username or "anonymous", self.host.password or "")
                self._ftp.set_pasv(True)
            elif self.host.protocol.lower() in ("sftp", "ssh"):
                self._loop = asyncio.new_event_loop()
                self._ssh = self._run(connect_ssh(self.host, self.known_hosts_path))
                self._sftp = self._run(self._ssh.start_sftp_client())
            else:
                raise ValueError("File transfers support FTP and SFTP")
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        if self._cancelled and exc_type is not None:
            raise TransferCancelled("Transfer cancelled") from None

    def _run(self, awaitable):
        async def operation():
            self._active_task = asyncio.current_task()
            work = asyncio.ensure_future(awaitable)
            try:
                async with asyncio.timeout(self.timeout) as self._deadline:
                    return await asyncio.shield(work)
            except TimeoutError as exc:
                # Connecting has its own, shorter limit.
                message = (f"SFTP operation timed out after {self.timeout:g} seconds without progress"
                           if self._deadline.expired() else error_text(exc))
                self._cancel_tasks.extend(asyncio.all_tasks())
                if self._ssh:
                    self._ssh.abort()
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
                raise TimeoutError(message) from None
            except asyncio.CancelledError:
                # A shielded operation can still own local files. Finish its
                # cancellation before the caller attempts to remove a partial.
                if self._ssh:
                    self._ssh.abort()
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
                raise TransferCancelled("Transfer cancelled") from None
            except Exception:
                if self._cancelled:
                    raise TransferCancelled("Transfer cancelled") from None
                raise
            finally:
                self._active_task = self._deadline = None
        return self._loop.run_until_complete(operation())

    def _data_moved(self):
        """Large files may take hours. Only a stalled transfer should time out."""
        if self._deadline and not self._deadline.expired():
            self._deadline.reschedule(self._loop.time() + self.timeout)

    def cancel(self):
        """May be called from the UI thread while a background operation runs."""
        if self._cancelled:
            return
        self._cancelled = True
        ftp = self._ftp
        if ftp:
            for connection in (ftp.data_socket, ftp.sock):
                if connection:
                    try:
                        connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
        loop, task = self._loop, self._active_task
        if loop and loop.is_running() and task:
            def abort():
                self._cancel_tasks = list(asyncio.all_tasks(loop))
                # Interrupt remote file cleanup as well as the transfer coroutine.
                if self._ssh:
                    self._ssh.abort()
                task.cancel()
            try:
                loop.call_soon_threadsafe(abort)
            except RuntimeError:
                pass

    def listdir(self, path="."):
        entries = []
        if self._ftp:
            # MLSD provides unambiguous names and metadata, unlike LIST output.
            try:
                listing = list(self._ftp.mlsd(path))
            except ftplib.error_perm as exc:
                if str(exc)[:3] not in ("500", "501", "502", "504"):
                    raise
                listing = self._legacy_ftp_listing(path)
            for name, facts in listing:
                kind = facts.get("type", "")
                if name in (".", "..") or kind in ("cdir", "pdir"):
                    continue
                modified = None
                if facts.get("modify"):
                    try:
                        modified = datetime.strptime(facts["modify"].split(".")[0], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        pass
                is_link = kind.casefold().startswith(("os.unix=slink", "os.unix=symlink")) or "unix.slink" in facts
                is_dir = kind == "dir" or (is_link and self._ftp_folder(posixpath.join(path, name)))
                entries.append(dict(name=name, is_dir=is_dir, is_link=is_link,
                                    size=int(facts.get("size", 0)), modified=modified))
        elif self._sftp:
            for name, attrs in self._run(self._list_sftp(path)):
                if name in (".", ".."):
                    continue
                entries.append(dict(name=name,
                                    is_dir=stat.S_ISDIR(attrs.permissions or 0),
                                    size=attrs.size or 0, modified=attrs.mtime))
        else:
            raise RuntimeError("Transfer client is not connected")
        return sorted(entries, key=lambda item: (not item["is_dir"], item["name"].casefold()))

    async def _list_sftp(self, path):
        """Describe the target of each symbolic link, so linked folders can be opened."""
        limit = asyncio.Semaphore(16)

        async def describe(entry):
            attrs = entry.attrs
            if stat.S_ISLNK(attrs.permissions or 0):
                try:
                    async with limit:
                        attrs = await self._sftp.stat(posixpath.join(path, entry.filename))
                except (asyncssh.SFTPConnectionLost, asyncssh.SFTPNoConnection):
                    raise
                except asyncssh.SFTPError:
                    pass  # Keep a broken or forbidden link in the listing.
            return entry.filename, attrs

        return await asyncio.gather(*map(describe, await self._sftp.readdir(path)))

    def _ftp_folder(self, path):
        previous = self._ftp.pwd()
        try:
            self._ftp.cwd(path)
        except ftplib.error_perm:
            return False
        self._ftp.cwd(previous)
        return True

    def _legacy_ftp_listing(self, path):
        """Older devices lack MLSD. Probe NLST entries without parsing LIST prose."""
        previous = self._ftp.pwd()
        listing = []
        try:
            self._ftp.cwd(path)
            directory = self._ftp.pwd()
            for raw_name in self._ftp.nlst():
                name = posixpath.basename(raw_name.rstrip("/"))
                if name in (".", "..", ""):
                    continue
                facts = {"type": "file"}
                try:
                    self._ftp.cwd(name)
                except ftplib.error_perm:
                    self._ftp.voidcmd("TYPE I")
                    try:
                        facts["size"] = self._ftp.size(name) or 0
                    except ftplib.error_perm:
                        facts["size"] = 0
                else:
                    facts["type"] = "dir"
                    self._ftp.cwd(directory)
                try:
                    response = self._ftp.sendcmd(f"MDTM {name}")
                    if response.startswith("213 "):
                        facts["modify"] = response[4:].strip()
                except ftplib.error_perm:
                    # Older servers may not expose timestamps, particularly
                    # for directories. Keep these explicitly unknown.
                    pass
                listing.append((name, facts))
        finally:
            self._ftp.cwd(previous)
        return listing

    def remote_entry(self, remote):
        """Inspect the current destination without treating access errors as absence."""
        if self._sftp:
            try:
                attrs = self._run(self._sftp.lstat(remote))
            except asyncssh.SFTPNoSuchFile:
                return None
            return dict(name=posixpath.basename(remote),
                        is_dir=stat.S_ISDIR(attrs.permissions or 0),
                        is_link=stat.S_ISLNK(attrs.permissions or 0),
                        size=attrs.size or 0, modified=attrs.mtime)
        if self._ftp:
            parent, name = posixpath.split(remote)
            # SIZE and CWD failures can mean either missing or forbidden. A
            # successful parent listing avoids conflating those FTP responses.
            entries = self.listdir(parent or ".")
            exact = next((entry for entry in entries if entry["name"] == name), None)
            if exact is not None:
                return exact
            # A server may resolve case differently from its displayed names.
            # Successful probes establish existence without assuming its rules.
            aliases = [entry for entry in entries if entry["name"].casefold() == name.casefold()]
            self._ftp.voidcmd("TYPE I")
            try:
                size = self._ftp.size(remote)
            except ftplib.error_perm as exc:
                if str(exc)[:3] not in ("500", "501", "502", "504", "550"):
                    raise
            else:
                if size is not None:
                    return dict(name=name, is_dir=False, is_link=any(entry.get("is_link") for entry in aliases),
                                size=size, modified=None)
            previous = self._ftp.pwd()
            try:
                self._ftp.cwd(remote)
            except ftplib.error_perm as exc:
                if str(exc)[:3] != "550":
                    raise
            else:
                self._ftp.cwd(previous)
                return dict(name=name, is_dir=True, size=0, modified=None)
            if aliases:
                raise FileExistsError("A remote entry differs only by letter case. Use its exact name or choose a different file name.")
            return None
        raise RuntimeError("Transfer client is not connected")

    def upload(self, local, remote, progress=None, *, overwrite=False):
        local = Path(local)
        total, done = local.stat().st_size, 0
        existing = self.remote_entry(remote)
        if existing:
            if existing["is_dir"]:
                raise IsADirectoryError("A remote folder already has this name. Choose a different file name.")
            if existing.get("is_link"):
                raise FileExistsError("The remote destination is a symbolic link. Upload to a regular file instead.")
            if not overwrite:
                raise FileExistsError("The remote file now exists. Select Upload again to review replacement.")
        if self._ftp:
            def report(block):
                nonlocal done
                done += len(block)
                if progress:
                    progress(done, total)
            with local.open("rb") as file:
                self._ftp.storbinary(f"STOR {remote}", file, blocksize=65536, callback=report)
        else:
            self._run(self._upload_sftp(local, remote, total, progress, overwrite=overwrite))

    async def _upload_sftp(self, local, remote, total, progress, *, overwrite):
        # Exclusive create guarantees that a new destination cannot silently
        # replace a file created after the preceding existence check.
        with local.open("rb") as source:
            async with self._sftp.open(remote, "wb" if overwrite else "xb") as destination:
                done = 0
                if progress:
                    progress(0, total)
                while block := source.read(262144):
                    await destination.write(block)
                    self._data_moved()
                    done += len(block)
                    if progress:
                        progress(done, total)

    def download(self, remote, local, progress=None, *, overwrite=True):
        local = Path(local)
        # A private staging folder keeps the partial out of view while giving
        # Finder a non-dot filename, even for destinations at the name limit.
        with tempfile.TemporaryDirectory(dir=local.parent, prefix=".pint-") as staging:
            # Own and close the handle even if AsyncSSH aborts a remote read.
            with tempfile.NamedTemporaryFile(dir=staging, suffix=".part", delete=False) as file:
                if self._ftp:
                    self._download_ftp(remote, file, progress)
                else:
                    self._run(self._download_sftp(remote, file, progress))
            # Finder honours UF_HIDDEN even after the file takes a normal name.
            # Only change our private staging file, before committing it.
            if sys.platform == "darwin" and not local.name.startswith("."):
                flags = os.lstat(file.name).st_flags
                if flags & stat.UF_HIDDEN:
                    os.chflags(file.name, flags & ~stat.UF_HIDDEN, follow_symlinks=False)
            if overwrite:
                os.replace(file.name, local)
            else:
                # Commit without replacing a file that arrived during a batch.
                os.link(file.name, local)

    def _download_ftp(self, remote, destination, progress):
        self._ftp.voidcmd("TYPE I")
        try:
            total = self._ftp.size(remote) or 0
        except ftplib.error_perm:
            total = 0
        done = 0

        def receive(block):
            nonlocal done
            destination.write(block)
            done += len(block)
            if progress:
                progress(done, total)

        self._ftp.retrbinary(f"RETR {remote}", receive, blocksize=65536)

    async def _download_sftp(self, remote, destination, progress):
        async with self._sftp.open(remote, "rb") as source:
            total = (await source.stat()).size or 0
            done = 0
            if progress:
                progress(0, total)
            while True:
                block = await source.read(262144)
                if not block:
                    break
                self._data_moved()
                destination.write(block)
                done += len(block)
                if progress:
                    progress(done, total)
            if done != total:
                raise OSError("Remote file size changed during download")

    def mkdir(self, path):
        if self._ftp:
            self._ftp.mkd(path)
        else:
            self._run(self._sftp.mkdir(path))

    def delete(self, path, is_dir=False):
        if self._ftp:
            (self._ftp.rmd if is_dir else self._ftp.delete)(path)
        else:
            self._run((self._sftp.rmdir if is_dir else self._sftp.remove)(path))

    def close(self):
        if self._ftp:
            try:
                self._ftp.close()
            finally:
                self._ftp = None
        if self._ssh:
            self._ssh.close()
            try:
                self._run(self._ssh.wait_closed())
            finally:
                self._ssh = self._sftp = None
        if self._loop:
            tasks = set(self._cancel_tasks) | asyncio.all_tasks(self._loop)
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                self._loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
            self._cancel_tasks.clear()
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            self._loop.close()
            self._loop = None
