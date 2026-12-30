"""Private staging and verified, non-replacing publication of manual updates."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


def _quarantine_mac(path: Path):
    """Ask Launch Services to mark just this download, preserving existing quarantine."""
    from ctypes import CDLL, byref, c_bool, c_char_p, c_long, c_void_p as ref

    cf = CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    services = CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    cf.CFURLCreateFromFileSystemRepresentation.argtypes = [ref, c_char_p, c_long, c_bool]
    cf.CFURLCreateFromFileSystemRepresentation.restype = ref
    cf.CFDictionaryCreate.argtypes = [ref, ref, ref, c_long, ref, ref]
    cf.CFDictionaryCreate.restype = ref
    cf.CFURLCopyResourcePropertyForKey.argtypes = [ref] * 4
    cf.CFURLCopyResourcePropertyForKey.restype = c_bool
    cf.CFURLSetResourcePropertyForKey.argtypes = [ref] * 4
    cf.CFURLSetResourcePropertyForKey.restype = c_bool
    cf.CFRelease.argtypes = [ref]
    cf.CFRelease.restype = None

    raw = os.fsencode(path)
    key = ref.in_dll(cf, "kCFURLQuarantinePropertiesKey")
    error = "Could not confirm macOS quarantine for this update."
    # URL properties are cached. Read back through a fresh file URL after writing.
    for verify in (False, True):
        url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), False)
        if not url:
            raise OSError(error)
        try:
            existing = ref()
            if not cf.CFURLCopyResourcePropertyForKey(url, key, byref(existing), None):
                raise OSError(error)
            if existing:
                cf.CFRelease(existing)
                return
            if verify:
                raise OSError(error)
            properties = cf.CFDictionaryCreate(
                None, byref(ref.in_dll(services, "kLSQuarantineTypeKey")),
                byref(ref.in_dll(services, "kLSQuarantineTypeWebDownload")), 1,
                byref(ref.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")),
                byref(ref.in_dll(cf, "kCFTypeDictionaryValueCallBacks")),
            )
            if not properties:
                raise OSError(error)
            try:
                if not cf.CFURLSetResourcePropertyForKey(url, key, properties, None):
                    raise OSError(error)
            finally:
                cf.CFRelease(properties)
        finally:
            cf.CFRelease(url)


def mark_download(path: Path):
    """Let the system warn before it opens a file that came from elsewhere."""
    if sys.platform == "darwin":
        _quarantine_mac(path)
    elif sys.platform == "win32":
        zone = Path(f"{path}:Zone.Identifier")
        try:
            with zone.open("xb") as stream:
                stream.write(b"[ZoneTransfer]\r\nZoneId=3\r\n")
        except FileExistsError:
            pass
        # Confirm an actual stream of this file, and retain the more restrictive
        # zone 4 if a security policy has already assigned it.
        with zone.open("rb") as stream:
            lines = stream.read(256).splitlines()
            if not os.path.samestat(os.fstat(stream.fileno()), path.stat()) or lines[:2] not in (
                [b"[ZoneTransfer]", b"ZoneId=3"], [b"[ZoneTransfer]", b"ZoneId=4"],
            ):
                raise OSError("Could not confirm the Windows security zone for this update.")
    else:
        raise OSError("Update downloads are unavailable on this operating system.")


class StagedDownload:
    def __init__(self, directory: Path, filename: str, size: int, sha256: str):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", filename) or size <= 0:
            raise ValueError("Invalid update details.")
        self._target = directory / filename
        self._size = size
        self._sha256 = sha256.lower()
        self.received = 0
        self._staging = tempfile.TemporaryDirectory(prefix=".pint-", dir=directory)
        try:
            self._file = tempfile.NamedTemporaryFile(dir=self._staging.name, suffix=".part", delete=False)
            self._partial = Path(self._file.name)
        except OSError:
            self._staging.cleanup()
            raise

    def write(self, data: bytes):
        try:
            if self.received + len(data) > self._size:
                raise ValueError("The update exceeds the expected file size.")
            if self._file.write(data) != len(data):
                raise OSError("Could not write the entire update.")
            self.received += len(data)
        except (ValueError, OSError):
            self.cancel()
            raise

    def finish(self) -> Path:
        try:
            self._file.flush()
            written = os.fstat(self._file.fileno())
            if self.received != self._size or written.st_size != self._size:
                raise ValueError("The update does not match the expected file size.")
            # Verify the file that will be published, including any changes on disk.
            self._file.seek(0)
            if hashlib.file_digest(self._file, "sha256").hexdigest() != self._sha256:
                raise ValueError("The update failed its SHA-256 check.")
            self._file.close()
            if not os.path.samestat(written, self._partial.lstat()):
                raise OSError("The temporary update file was replaced.")
            if sys.platform == "darwin":
                flags = self._partial.lstat().st_flags
                if flags & stat.UF_HIDDEN:
                    os.chflags(self._partial, flags & ~stat.UF_HIDDEN, follow_symlinks=False)
            mark_download(self._partial)
            # Link on the same volume so the name appears atomically with its
            # security metadata, even if another download finishes concurrently.
            target = self._target
            for i in range(1, 101):
                try:
                    os.link(self._partial, target)
                    return target
                except FileExistsError:
                    target = self._target.with_stem(f"{self._target.stem} ({i})")
            raise FileExistsError("Too many copies of this update in Downloads.")
        finally:
            self.cancel()

    def cancel(self):
        try:
            self._file.close()
        finally:
            self._staging.cleanup()
