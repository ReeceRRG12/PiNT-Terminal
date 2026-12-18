"""Only verified, OS-marked manual downloads may leave private staging."""
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from pint_terminal import update_storage
from pint_terminal.update_storage import StagedDownload


PAYLOAD = b"synthetic update"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
FILENAME = "PiNT-Terminal-1.2.3-Windows-x64.exe" if sys.platform == "win32" else "PiNT-Terminal-1.2.3-macOS-arm64.dmg"


def stage(folder):
    return StagedDownload(folder, FILENAME, len(PAYLOAD), DIGEST)


def test_streamed_update_becomes_available_only_after_verification(tmp_path, monkeypatch):
    observed = []

    def mark(path):
        assert path.read_bytes() == PAYLOAD
        assert not (tmp_path / FILENAME).exists()
        observed.append(path.stat())

    monkeypatch.setattr(update_storage, "_mark_download", mark)
    download = stage(tmp_path)
    assert download.received == 0
    download.write(PAYLOAD[:3])
    assert download.received == 3
    assert not (tmp_path / FILENAME).exists()
    download.write(PAYLOAD[3:])
    assert download.received == len(PAYLOAD)
    assert not (tmp_path / FILENAME).exists()
    target = download.finish()
    download.cancel()
    assert target == tmp_path / FILENAME
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_bytes() == PAYLOAD
    assert os.path.samestat(observed[0], target.stat())


def test_atomic_publication_preserves_files_arriving_during_transfer(tmp_path, monkeypatch):
    monkeypatch.setattr(update_storage, "_mark_download", lambda path: None)
    first, second = stage(tmp_path), stage(tmp_path)
    first.write(PAYLOAD)
    second.write(PAYLOAD)
    existing = tmp_path / FILENAME
    existing.write_bytes(b"already here")
    for i, download in enumerate((first, second), 1):
        target = download.finish()
        assert target == existing.with_stem(f"{existing.stem} ({i})")
        assert target.read_bytes() == PAYLOAD
    assert existing.read_bytes() == b"already here"
    assert len(list(tmp_path.iterdir())) == 3


@pytest.mark.parametrize("name", ["../bad.exe", "/bad.dmg", r"..\bad.exe", "file.exe:stream"])
def test_names_cannot_escape_downloads(tmp_path, name):
    with pytest.raises(ValueError):
        StagedDownload(tmp_path, name, len(PAYLOAD), DIGEST)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("data", "error"), [
    (PAYLOAD[:-1], "size"), (PAYLOAD + b"!", "size"), (PAYLOAD.upper(), "SHA-256"),
])
def test_reject_unverified_download_and_remove_partial(tmp_path, monkeypatch, data, error):
    monkeypatch.setattr(update_storage, "_mark_download", lambda path: pytest.fail("Unverified file"))
    download = stage(tmp_path)
    with pytest.raises(ValueError, match=error):
        download.write(data)
        download.finish()
    assert not list(tmp_path.iterdir())


def test_check_size_on_disk(tmp_path):
    download = stage(tmp_path)
    download.write(PAYLOAD)
    download._file.truncate(1)
    with pytest.raises(ValueError, match="size"):
        download.finish()
    assert not list(tmp_path.iterdir())


def test_same_size_disk_corruption_is_rejected(tmp_path):
    download = stage(tmp_path)
    download.write(PAYLOAD)
    download._file.seek(0)
    download._file.write(PAYLOAD.upper())
    with pytest.raises(ValueError, match="SHA-256"):
        download.finish()
    assert not list(tmp_path.iterdir())


def test_cancellation_never_publishes_even_after_all_bytes_arrive(tmp_path):
    download = stage(tmp_path)
    download.write(PAYLOAD)
    download.cancel()
    download.cancel()
    with pytest.raises(ValueError):
        download.finish()
    assert not list(tmp_path.iterdir())


def test_unsupported_platform_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(update_storage, "sys", SimpleNamespace(platform="unknown"))
    download = stage(tmp_path)
    download.write(PAYLOAD)
    with pytest.raises(OSError, match="operating system"):
        download.finish()
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform == "win32", reason="Simulate an ordinary file on a non-NTFS volume")
def test_ordinary_file_cannot_substitute_for_windows_zone_stream(tmp_path, monkeypatch):
    monkeypatch.setattr(update_storage, "sys", SimpleNamespace(platform="win32"))
    download = stage(tmp_path)
    download.write(PAYLOAD)
    with pytest.raises(OSError, match="security zone"):
        download.finish()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["write", "mark", "link"])
def test_storage_failure_discards_partial(tmp_path, monkeypatch, failure):
    def fail(*args):
        raise OSError("unavailable")

    download = stage(tmp_path)
    monkeypatch.setattr(update_storage, "_mark_download", fail if failure == "mark" else lambda path: None)
    if failure == "write":
        monkeypatch.setattr(download._file, "write", fail)
    if failure == "link":
        monkeypatch.setattr(os, "link", fail)
    with pytest.raises(OSError, match="unavailable"):
        download.write(PAYLOAD)
        download.finish()
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires macOS Launch Services")
def test_native_mac_quarantine_survives_publication(tmp_path):
    download = stage(tmp_path)
    download.write(PAYLOAD)
    os.chflags(download._partial, stat.UF_HIDDEN | stat.UF_NODUMP)
    target = download.finish()
    assert not target.stat().st_flags & stat.UF_HIDDEN
    assert target.stat().st_flags & stat.UF_NODUMP
    assert not target.stat().st_mode & 0o111
    command = ["/usr/bin/xattr", "-p", "com.apple.quarantine", str(target)]
    quarantine = subprocess.check_output(command)
    assert int(quarantine.split(b";", 1)[0], 16) & 1
    update_storage._mark_download(target)
    assert subprocess.check_output(command) == quarantine


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows alternate data streams")
@pytest.mark.parametrize("existing", [False, True])
def test_native_windows_zone_survives_publication(tmp_path, existing):
    download = stage(tmp_path)
    download.write(PAYLOAD)
    if existing:
        Path(f"{download._partial}:Zone.Identifier").write_bytes(b"[ZoneTransfer]\r\nZoneId=4\r\n")
    target = download.finish()
    marker = Path(f"{target}:Zone.Identifier").read_bytes()
    assert marker.splitlines() == [b"[ZoneTransfer]", b"ZoneId=4" if existing else b"ZoneId=3"]
