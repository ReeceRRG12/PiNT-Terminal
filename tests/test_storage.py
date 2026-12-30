import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import sqlite3
import stat
import warnings
import zipfile

import pytest

from pint_terminal.models import Group, Host
from pint_terminal.recordings import RecordingError, RecordStore, _read_only_uri
from pint_terminal.vault import VaultError, Workspace


@pytest.fixture
def host():
    return Host(name="Bridge switch", address="192.0.2.47", username="engineer", password="private-device-password", group="Private vessel")


@pytest.fixture
def workspace(tmp_path, host):
    workspace = Workspace.create(tmp_path / "devices.pint", "a long test workspace passphrase")
    workspace.hosts.append(host)
    workspace.settings = {"theme": "dark", "tabs": [host.id]}
    workspace.save()
    return workspace


def test_host_roundtrip_and_defaults(host):
    assert Host.from_dict(host.to_dict()) == host
    assert Host(protocol="telnet").port == 23
    assert Host(protocol="ftp").port == 21
    with pytest.raises(ValueError):
        Host(name="invalid", address="host", protocol="http").validate()
    with pytest.raises(ValueError):
        Host(name="invalid", address="host", port=True).validate()
    with pytest.raises(ValueError):
        Host.from_dict({"name": "host", "address": "host", "surprise": True})


def test_passwords_are_left_out_of_printed_profiles():
    secret = "never print this"
    assert secret not in repr([Host(name="Switch", address="192.0.2.1", password=secret), Group("Lab", password=secret)])


def test_workspace_encrypts_every_host_field_and_uses_fresh_nonces(workspace, host):
    previous = workspace.path.read_bytes()
    for value in (host.name, host.address, host.username, host.password, host.group, "theme"):
        assert value.encode() not in previous
    workspace.save()
    assert workspace.path.read_bytes() != previous
    reopened = Workspace.open(workspace.path, "a long test workspace passphrase")
    assert reopened.hosts == workspace.hosts
    assert reopened.settings == workspace.settings
    assert reopened.key == workspace.key
    if os.name == "posix":
        assert stat.S_IMODE(workspace.path.stat().st_mode) == 0o600


def test_wrong_password_and_workspace_tamper_fail_closed(workspace):
    with pytest.raises(VaultError, match="passphrase"):
        Workspace.open(workspace.path, "incorrect password")
    envelope = json.loads(workspace.path.read_bytes())
    ciphertext = bytearray(base64.b64decode(envelope["ciphertext"]))
    ciphertext[-1] ^= 1
    envelope["ciphertext"] = base64.b64encode(ciphertext).decode()
    workspace.path.write_text(json.dumps(envelope))
    with pytest.raises(VaultError, match="damaged"):
        Workspace.open(workspace.path, "a long test workspace passphrase")


def test_hostile_kdf_is_rejected_before_derivation(workspace, monkeypatch):
    import pint_terminal.vault as vault
    envelope = json.loads(workspace.path.read_bytes())
    envelope["kdf"]["n"] = 2**50
    workspace.path.write_text(json.dumps(envelope))
    monkeypatch.setattr(vault, "_derive", lambda *_: pytest.fail("Untrusted KDF parameters reached derivation"))
    with pytest.raises(VaultError, match="key derivation"):
        Workspace.open(workspace.path, "anything")


def test_recordings_persist_encrypt_and_page(tmp_path, host):
    path, key = tmp_path / "recordings.sqlite", os.urandom(32)
    with RecordStore(path, key) as store:
        session_id = store.start_session(host)
        for index in range(230):
            store.append_output(session_id, f"secret remote output {index}\r\n")
            store.append_lines(session_id, [([(str(index), "00ff00")], False, False)])
        store.event(session_id, "private reconnect event")
        store.finish_session(session_id, "disconnected")
        assert store.output_count(session_id) == store.line_count(session_id) == 230
        assert store.read_output(session_id, 228, 10) == ["secret remote output 228\r\n", "secret remote output 229\r\n"]
        assert len(store.read_output(session_id)) == 200
        assert store.read_lines(session_id, 220, 2)[0][0]["data"] == "220"
        assert store.read_output(session_id, 1000, 1) == []
        assert store.read_events(session_id)[0]["text"] == "private reconnect event"
        store.verify()
    with RecordStore(path, key) as reopened:
        metadata = reopened.list_sessions()[0]
        assert metadata["name"] == host.name
        assert metadata["status"] == "disconnected"
        assert metadata["ended"] is not None
        assert reopened.output_count(session_id) == 230
    raw = path.read_bytes()
    for value in (host.name, host.address, "secret remote output", "private reconnect event", "disconnected"):
        assert value.encode() not in raw


def test_history_rows_are_compact_and_keep_every_cell(tmp_path, host):
    plain = dict(fg="default", bg="default", bold=False, italics=False, underscore=False,
                 strikethrough=False, reverse=False, blink=False)
    row = [dict(plain, data=char) for char in "Gi1/0/1  connected  "]
    row += [dict(plain, data=char, fg="green", bold=True) for char in "up"]
    # A wide character occupies two cells, and a combined one has two code points.
    row += [dict(plain, data=data) for data in ("界", "", "e\u0301", "x")]
    cells = [tuple(cell[key] for key in ("data", *plain)) for cell in row]
    path, key = tmp_path / "recordings.sqlite", os.urandom(32)
    with RecordStore(path, key) as store:
        session_id = store.start_session(host)
        store.append_lines(session_id, [(cells, False, False), ([], False, True), (cells, True, True)])
        # Rows written by 0.7.0 and earlier hold one full object per cell.
        store._append("lines", session_id, row)
        wrapped = [dict(row[0], cont=True), *row[1:-1], dict(row[-1], wrap=True)]
        assert store.read_lines(session_id, 0, 10) == [row, [], wrapped, row]
        store.verify()
        sizes = [size for size, in store._connection.execute("SELECT length(payload) FROM lines ORDER BY position")]
    assert sizes[0] * 10 < sizes[3]


def test_recordings_wrong_key_and_modified_ciphertext_fail(tmp_path, host):
    path, key = tmp_path / "recordings.sqlite", os.urandom(32)
    with RecordStore(path, key) as store:
        session_id = store.start_session(host)
        store.append_output(session_id, "sensitive result")
    with pytest.raises(RecordingError):
        RecordStore(path, os.urandom(32))
    with closing(sqlite3.connect(path)) as connection, connection:
        payload = bytearray(connection.execute("SELECT payload FROM outputs").fetchone()[0])
        payload[-1] ^= 1
        connection.execute("UPDATE outputs SET payload=?", (bytes(payload),))
    with RecordStore(path, key) as store:
        with pytest.raises(RecordingError, match="authenticated"):
            store.read_output(session_id)


def test_ciphertexts_cannot_be_swapped_between_positions(tmp_path, host):
    path, key = tmp_path / "recordings.sqlite", os.urandom(32)
    with RecordStore(path, key) as store:
        session_id = store.start_session(host)
        store.append_output(session_id, "first")
        store.append_output(session_id, "second")
    with closing(sqlite3.connect(path)) as connection, connection:
        payloads = connection.execute("SELECT payload FROM outputs ORDER BY position").fetchall()
        connection.execute("UPDATE outputs SET payload=? WHERE position=0", payloads[1])
    with RecordStore(path, key) as store:
        with pytest.raises(RecordingError):
            store.read_output(session_id)


def test_concurrent_recording_and_closed_store(tmp_path, host):
    store = RecordStore(tmp_path / "recordings.sqlite", os.urandom(32))
    session_id = store.start_session(host)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda value: store.append_output(session_id, str(value)), range(80)))
    assert set(store.read_output(session_id)) == {str(value) for value in range(80)}
    assert store.output_count(session_id) == 80
    with pytest.raises(ValueError):
        store.read_output(session_id, -1)
    with pytest.raises(RecordingError, match="does not exist"):
        store.append_output("missing", "output")
    store.close()
    store.close()
    with pytest.raises(RecordingError, match="closed"):
        store.list_sessions()


def test_recording_batch_commits_together_and_rolls_back_on_failure(tmp_path, host):
    with RecordStore(tmp_path / "batched.sqlite", os.urandom(32)) as store:
        session_id = store.start_session(host)
        with store.transaction():
            store.append_output(session_id, "batch output")
            with store.transaction():
                for index in range(100):
                    store.append_lines(session_id, [([(str(index),)], False, False)])
        assert store.line_count(session_id) == 100
        assert store.read_output(session_id) == ["batch output"]
        with pytest.raises(RecordingError):
            with store.transaction():
                store.append_output(session_id, "must be rolled back")
                store.append_lines(session_id, [([("must be rolled back",)], False, False)])
                store.append_output("missing session", "fail")
        assert store.line_count(session_id) == 100
        assert store.read_output(session_id) == ["batch output"]


def test_resumed_recording_clears_ended_timestamp(tmp_path, host):
    with RecordStore(tmp_path / "resumed.sqlite", os.urandom(32)) as store:
        session_id = store.start_session(host)
        store.finish_session(session_id, "Disconnected")
        assert store.list_sessions()[0]["ended"] is not None
        store.set_session_status(session_id, "Connected")
        metadata = store.list_sessions()[0]
        assert metadata["status"] == "Connected"
        assert metadata["ended"] is None


def damage(path, table, session_id):
    """Change one bit of the first stored entry."""
    column = "id" if table == "sessions" else "session_id"
    with closing(sqlite3.connect(path)) as connection, connection:
        rowid, payload = connection.execute(f"SELECT rowid, payload FROM {table} WHERE {column}=?", (session_id,)).fetchone()
        payload = bytearray(payload)
        payload[-1] ^= 1
        connection.execute(f"UPDATE {table} SET payload=? WHERE rowid=?", (bytes(payload), rowid))


@pytest.mark.parametrize("table", ["sessions", "outputs", "events", "lines"])
def test_one_damaged_recording_does_not_hide_or_block_the_others(workspace, tmp_path, table):
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        ids = [store.start_session(Host(name=name, address="192.0.2.1")) for name in ("first", "damaged", "last")]
        for session_id in ids:
            store.append_output(session_id, "output " + session_id)
            store.event(session_id, "Connected")
            store.append_lines(session_id, [([("a line",)], False, False)])
    damage(workspace.recordings_path, table, ids[1])
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        sessions = {session["id"]: session for session in store.list_sessions()}
        assert sessions.keys() == set(ids)
        assert sessions[ids[1]]["name"] == ("Damaged recording" if table == "sessions" else "damaged")
        if table == "sessions":
            assert store.list_sessions()[-1]["id"] == ids[1]
            assert store.read_output(ids[1]) == ["output " + ids[1]]
            assert store.widths(ids[1]) == {}
        bundle = workspace.export_bundle(tmp_path / "backup.pintbundle", store)
        assert [session["id"] for session in workspace.left_out_recordings] == [ids[1]]
        assert store.output_count(ids[1]) == 1
    restored = Workspace.import_bundle(bundle, tmp_path / "restored.pint", "a long test workspace passphrase")
    with RecordStore(restored.recordings_path, restored.key) as store:
        assert {session["id"] for session in store.list_sessions()} == {ids[0], ids[2]}
        assert store.read_output(ids[2]) == ["output " + ids[2]]
    # A later export of a sound workspace does not repeat the earlier warning.
    restored.export_bundle(tmp_path / "again.pintbundle")
    assert restored.left_out_recordings == []


def test_damaged_index_neither_hides_output_nor_spoils_an_export(workspace, tmp_path, host):
    output = [f"line {number}" for number in range(300)]
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        session_id = store.start_session(host)
        for data in output:
            store.append_output(session_id, data)
    # Lose one entry from a page of the index, as a damaged entry count does.
    data = bytearray(workspace.recordings_path.read_bytes())
    leaves = [page for page in range(4096, len(data), 4096) if data[page] == 10 and data[page + 3:page + 5] > b"\x00\x40"]
    count = int.from_bytes(data[leaves[0] + 3:leaves[0] + 5], "big") - 1
    data[leaves[0] + 3:leaves[0] + 5] = count.to_bytes(2, "big")
    workspace.recordings_path.write_bytes(data)
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        assert store.output_count(session_id) == len(output) - 1
        with pytest.raises(RecordingError, match="missing"):
            store.read_output(session_id, limit=len(output))
        bundle = workspace.export_bundle(tmp_path / "backup.pintbundle", store)
    assert workspace.left_out_recordings == []
    restored = Workspace.import_bundle(bundle, tmp_path / "restored.pint", "a long test workspace passphrase")
    with RecordStore(restored.recordings_path, restored.key) as store:
        assert store.read_output(session_id, limit=len(output)) == output


def test_damaged_table_definition_gives_the_usual_message(workspace, host):
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        store.start_session(host)
    data = workspace.recordings_path.read_bytes()
    assert data.count(b"CREATE TABLE events") == 1
    # SQLite quotes the damaged text in its own message, which Python cannot decode.
    workspace.recordings_path.write_bytes(data.replace(b"CREATE TABLE events", b"CREATE \xd4ABLE events"))
    with pytest.raises(RecordingError, match="could not be opened or authenticated"):
        RecordStore(workspace.recordings_path, workspace.key)


def test_export_reports_a_damaged_database(workspace, tmp_path, host):
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        session_id = store.start_session(host)
        for index in range(200):
            store.append_output(session_id, f"{index} " + "x" * 2000)
    data = bytearray(workspace.recordings_path.read_bytes())
    data[len(data) // 2:len(data) // 2 + 4096] = b"\xff" * 4096
    workspace.recordings_path.write_bytes(data)
    with pytest.raises(VaultError, match="could not be exported"):
        workspace.export_bundle(tmp_path / "backup.pintbundle")
    assert not (tmp_path / "backup.pintbundle").exists()


def test_open_recordings_use_no_shared_memory_and_cannot_be_opened_twice(tmp_path, host, monkeypatch):
    path, key = tmp_path / "recordings.sqlite", os.urandom(32)
    with RecordStore(path, key) as store:
        store.append_output(store.start_session(host), "output")
        # A mapped file ends the whole app if the drive holding it goes away.
        assert Path(f"{path}-wal").exists() and not Path(f"{path}-shm").exists()
        connect = sqlite3.connect
        monkeypatch.setattr(sqlite3, "connect", lambda *args, **options: connect(*args, **dict(options, timeout=0)))
        with pytest.raises(RecordingError, match="already open in another copy"):
            RecordStore(path, key)
        store.append_output(store.list_sessions()[0]["id"], "still working")
    with RecordStore(path, key) as store:
        assert store.output_count(store.list_sessions()[0]["id"]) == 2


@pytest.mark.parametrize(("path", "uri"), [
    (PurePosixPath("/Users/me/50% off?/a b.sqlite"), "file:///Users/me/50%25%20off%3F/a%20b.sqlite?mode=ro"),
    (PureWindowsPath(r"C:\Users\me\a b.sqlite"), "file:///C:/Users/me/a%20b.sqlite?mode=ro"),
    (PureWindowsPath(r"\\127.0.0.1\missing\a b.sqlite"), "file:////127.0.0.1/missing/a%20b.sqlite?mode=ro"),
])
def test_database_address_is_accepted_for_local_and_network_paths(path, uri):
    assert _read_only_uri(path) == uri
    # The file is missing, but SQLite must not reject the address itself.
    with pytest.raises(sqlite3.OperationalError, match="unable to open"):
        sqlite3.connect(uri, uri=True)


def test_terminal_width_is_saved_when_it_changes(tmp_path, host):
    with RecordStore(tmp_path / "recordings.sqlite", os.urandom(32)) as store:
        session_id = store.start_session(host)
        for data, columns in (("a", 80), ("b", 80), ("", 90), ("c", 120), ("d", None), ("e", 80)):
            store.append_output(session_id, data, columns)
        store.set_session_status(session_id, "Connected")
        store.finish_session(session_id, "Session ended")
        assert store.read_output(session_id) == ["a", "b", "c", "d", "e"]
        assert store.widths(session_id) == {0: 80, 2: 120, 4: 80}
        store.verify()
        assert store.widths(store.start_session(host)) == {}


def test_terminal_width_is_saved_again_if_it_could_not_be(tmp_path, host, monkeypatch):
    def fail(_session_id):
        raise RecordingError("disk full")
    with RecordStore(tmp_path / "recordings.sqlite", os.urandom(32)) as store:
        session_id = store.start_session(host)
        with monkeypatch.context() as patched, pytest.raises(RecordingError):
            patched.setattr(store, "_metadata", fail)
            store.append_output(session_id, "a", 80)
        assert store.read_output(session_id) == []
        store.append_output(session_id, "a", 80)
        assert store.widths(session_id) == {0: 80}


def test_first_ending_of_a_session_is_kept(tmp_path, host):
    with RecordStore(tmp_path / "recordings.sqlite", os.urandom(32)) as store:
        session_id = store.start_session(host)
        store.finish_session(session_id, "Recording failed: disk problem")
        first = store.list_sessions()[0]
        store.finish_session(session_id, "Disconnected")
        assert store.list_sessions()[0] == first
        store.set_session_status(session_id, "Connected")
        store.finish_session(session_id, "Session ended")
        assert store.list_sessions()[0]["status"] == "Session ended"


@pytest.mark.parametrize("legacy", [False, True])
def test_saving_does_not_recreate_a_folder_that_has_moved(tmp_path, host, legacy):
    folder, moved = tmp_path / "Network", tmp_path / "Network moved"
    workspace = Workspace.create(folder / "devices.pint", "a long test workspace passphrase")
    if legacy:
        workspace._legacy_workspace_bytes = b"original"
    folder.rename(moved)
    workspace.hosts.append(host)
    with pytest.raises(VaultError, match="backup could not be saved" if legacy else "folder is missing"):
        workspace.save()
    assert not folder.exists()
    moved.rename(folder)
    workspace.save()
    assert Workspace.open(folder / "devices.pint", "a long test workspace passphrase").hosts == [host]


def test_stale_unlock_cannot_create_a_database_beside_a_different_vault(workspace, tmp_path):
    replacement = Workspace.create(tmp_path / "new.pint", "replacement passphrase")
    replacement.path.replace(workspace.path)
    with pytest.raises(VaultError, match="changed"):
        workspace.open_recordings()
    assert not workspace.recordings_path.exists()
    current = Workspace.open(workspace.path, "replacement passphrase")
    with current.open_recordings():
        pass


def test_vault_replaced_during_export_cannot_be_mixed_with_old_recordings(workspace, tmp_path, host, monkeypatch):
    replacement = Workspace.create(tmp_path / "replacement.pint", "replacement passphrase")
    with workspace.open_recordings() as store:
        session = store.start_session(host)
        store.append_output(session, "original recording")
        copy = store.copy_to

        def replace_during_copy(path):
            replacement.path.replace(workspace.path)
            return copy(path)

        monkeypatch.setattr(store, "copy_to", replace_during_copy)
        bundle = workspace.export_bundle(tmp_path / "copy.pintbundle", store)
    restored = Workspace.import_bundle(bundle, tmp_path / "restored.pint", "a long test workspace passphrase")
    with restored.open_recordings() as store:
        assert store.read_output(session) == ["original recording"]
    assert Workspace.open(workspace.path, "replacement passphrase").key == replacement.key


def test_reused_folder_preserves_both_workspaces(tmp_path, host):
    original = tmp_path / "Network"
    moved = tmp_path / "Previous"
    workspace = Workspace.create(original / "devices.pint", "original passphrase")
    workspace.hosts.append(host)
    workspace.save()
    with RecordStore(workspace.recordings_path, workspace.key):
        pass
    original.rename(moved)
    replacement = Workspace.create(workspace.path, "another passphrase")
    with RecordStore(replacement.recordings_path, replacement.key) as store:
        session = store.start_session(host)
        store.append_output(session, "other recording")
    saved = replacement.path.read_bytes()
    with pytest.raises(VaultError, match="changed"):
        workspace.save()
    with pytest.raises(VaultError, match="changed"):
        workspace.export_bundle(tmp_path / "stale.pintbundle")
    assert not (tmp_path / "stale.pintbundle").exists()
    assert replacement.path.read_bytes() == saved
    reopened = Workspace.open(replacement.path, "another passphrase")
    with RecordStore(reopened.recordings_path, reopened.key) as store:
        assert store.read_output(session) == ["other recording"]
    assert Workspace.open(moved / "devices.pint", "original passphrase").hosts == [host]


def test_save_checks_for_changes_after_writing_the_temporary_file(workspace, monkeypatch):
    newer = Workspace.open(workspace.path, "a long test workspace passphrase")
    newer.hosts[0].name = "Newer name"
    sync = os.fsync

    def change_during_save(fd):
        sync(fd)
        monkeypatch.setattr(os, "fsync", sync)
        newer.save()

    monkeypatch.setattr(os, "fsync", change_during_save)
    with pytest.raises(VaultError, match="changed"):
        workspace.save()
    assert Workspace.open(workspace.path, "a long test workspace passphrase").hosts[0].name == "Newer name"
    assert not list(workspace.path.parent.glob(f".{workspace.path.name}.*"))


def test_deleted_vault_can_only_be_restored_beside_its_own_recordings(workspace, tmp_path):
    with workspace.open_recordings():
        workspace.path.unlink()
        workspace.save()
        assert Workspace.open(workspace.path, "a long test workspace passphrase").key == workspace.key
    workspace.path.unlink()
    workspace.recordings_path.rename(tmp_path / "previous.sqlite")
    with RecordStore(workspace.recordings_path, os.urandom(32)):
        with pytest.raises(VaultError, match="changed"):
            workspace.save()
    assert not workspace.path.exists()


def test_saving_replaces_a_deleted_workspace_but_not_one_that_has_moved(workspace, tmp_path):
    with RecordStore(workspace.recordings_path, workspace.key):
        pass
    workspace.path.unlink()
    workspace.save()  # Its recordings could not be opened again without it.
    assert Workspace.open(workspace.path, "a long test workspace passphrase").key == workspace.key
    moved = [(path, tmp_path / f"moved {path.name}") for path in (workspace.path, workspace.recordings_path)]
    for path, target in moved:
        path.rename(target)
    with pytest.raises(VaultError, match="no longer in this folder"):
        workspace.save()
    assert not workspace.path.exists()
    for path, target in moved:
        target.rename(path)
    workspace.save()


def test_leftover_log_is_never_merged_into_another_workspace(workspace, host, tmp_path):
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        store.append_output(store.start_session(host), "saved")
        bundle = workspace.export_bundle(tmp_path / "backup.pintbundle", store)
        log = Path(f"{workspace.recordings_path}-wal").read_bytes()
    # A crash leaves this file behind, and its name doesn't show that it matters.
    leftover = tmp_path / "other.sessions.sqlite-wal"
    leftover.write_bytes(log)
    for make in (lambda path: Workspace.create(path, "another passphrase"), workspace.save_copy,
                 lambda path: Workspace.import_bundle(bundle, path, "a long test workspace passphrase")):
        with pytest.raises(VaultError, match="already exists|Choose a new"):
            make(tmp_path / "other.pint")
    with pytest.raises(RecordingError, match="Put it back.*move other.sessions.sqlite-wal elsewhere"):
        RecordStore(tmp_path / "other.sessions.sqlite", workspace.key)
    assert leftover.read_bytes() == log
    assert sorted(path.name for path in tmp_path.glob("other*")) == [leftover.name]
    # If the recordings are gone for good, this is the way back in.
    leftover.rename(tmp_path / "kept")
    with RecordStore(tmp_path / "other.sessions.sqlite", workspace.key) as store:
        assert store.list_sessions() == []


def rename_folder(path):
    return path.parent.rename(path.parent.with_name("Renamed")) / path.name


def move_to_another_drive(path):
    shutil.copytree(path.parent, path.parent.with_name("Copied"))
    shutil.rmtree(path.parent)


def rename_file(path):
    path.rename(path.with_name("renamed.sqlite"))


def replace_file(path):
    shutil.copy(path, path.with_name("newer"))
    path.with_name("newer").replace(path)


@pytest.mark.skipif(os.name == "nt", reason="Windows does not let an open file be moved")
@pytest.mark.parametrize("change", [rename_folder, move_to_another_drive, rename_file, replace_file, Path.unlink])
def test_output_is_refused_only_if_it_could_not_be_found_again(tmp_path, host, change):
    path, key = tmp_path / "Network" / "devices.sessions.sqlite", os.urandom(32)
    with RecordStore(path, key) as store:
        session_id = store.start_session(host)
        store.append_output(session_id, "before")
        new_path = change(path)
        if new_path:
            store.append_output(session_id, "after")
        else:
            with pytest.raises(RecordingError, match="no longer at"):
                store.append_output(session_id, "after")
    if new_path:
        with RecordStore(new_path, key) as store:
            assert store.read_output(session_id) == ["before", "after"]


def test_pasted_line_break_does_not_lock_a_workspace(tmp_path):
    for number, (created, typed) in enumerate([("portable passphrase", "portable passphrase\n"), ("portable passphrase\n", "portable passphrase")]):
        path = tmp_path / f"{number}.pint"
        workspace = Workspace.create(path, created)
        assert Workspace.open(path, typed).key == workspace.key
        bundle = workspace.export_bundle(tmp_path / f"{number}.pintbundle")
        assert Workspace.import_bundle(bundle, tmp_path / f"{number} copy.pint", typed).key == workspace.key
        with pytest.raises(VaultError, match="incorrect"):
            Workspace.open(path, "portable passphrase ")


def test_portable_bundle_includes_live_wal_and_reopens(workspace, host, tmp_path):
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        session_id = store.start_session(host)
        store.append_output(session_id, "output still in the WAL")
        store.append_lines(session_id, [([("historic line",)], False, False)])
        bundle = workspace.export_bundle(tmp_path / "backup.pintbundle", store)
        restored = Workspace.import_bundle(bundle, tmp_path / "restored" / "devices.pint", "a long test workspace passphrase")
    assert restored.hosts == workspace.hosts
    with RecordStore(restored.recordings_path, restored.key) as restored_store:
        assert restored_store.read_output(session_id) == ["output still in the WAL"]
        assert [cell["data"] for cell in restored_store.read_lines(session_id, 0, 1)[0]] == ["historic line"]


@pytest.mark.parametrize("arrival", ["vault", "recordings", "pending log"])
def test_import_preserves_a_destination_taken_during_verification(workspace, tmp_path, host, monkeypatch, arrival):
    with workspace.open_recordings() as store:
        store.append_output(store.start_session(host), "backup")
        bundle = workspace.export_bundle(tmp_path / "backup.pintbundle", store)
    destination = tmp_path / "restored.pint"
    database = destination.with_suffix(".sessions.sqlite")
    paths = {"vault": destination, "recordings": database, "pending log": Path(f"{database}-wal")}
    verify = RecordStore.verify

    def busy_folder(store):
        verify(store)
        paths[arrival].write_bytes(b"another copy")

    monkeypatch.setattr(RecordStore, "verify", busy_folder)
    with pytest.raises(VaultError, match="new workspace location"):
        Workspace.import_bundle(bundle, destination, "a long test workspace passphrase")
    assert paths[arrival].read_bytes() == b"another copy"
    assert [name for name, path in paths.items() if path.exists()] == [arrival]


def test_import_wrong_password_leaves_no_destination(workspace, tmp_path):
    bundle = workspace.export_bundle(tmp_path / "backup.zip")
    destination = tmp_path / "restored.pint"
    with pytest.raises(VaultError):
        Workspace.import_bundle(bundle, destination, "wrong")
    assert not destination.exists()
    assert not destination.with_suffix(".sessions.sqlite").exists()


@pytest.mark.parametrize("extra", ["../escaped.txt", "/absolute.txt", "nested/workspace.pint", "sessions.sqlite/", "workspace.pint"])
def test_import_rejects_unsafe_or_duplicate_entries(tmp_path, extra):
    bundle = tmp_path / "hostile.zip"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("workspace.pint", b"not a workspace")
            archive.writestr(extra, b"untrusted")
    with pytest.raises(VaultError):
        Workspace.import_bundle(bundle, tmp_path / "imported.pint", "password")
    assert not (tmp_path / "imported.pint").exists()
    assert not (tmp_path.parent / "escaped.txt").exists()


def test_import_rejects_symlink_and_size_limit(tmp_path, monkeypatch):
    import pint_terminal.vault as vault
    bundle = tmp_path / "hostile.zip"
    member = zipfile.ZipInfo("workspace.pint")
    member.create_system = 3
    member.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(member, "outside")
    with pytest.raises(VaultError, match="unsafe"):
        Workspace.import_bundle(bundle, tmp_path / "imported.pint", "password")
    monkeypatch.setattr(vault, "MAX_WORKSPACE_BYTES", 16)
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("workspace.pint", b"x" * 17)
    with pytest.raises(VaultError, match="unsafe"):
        Workspace.import_bundle(bundle, tmp_path / "imported.pint", "password")


def test_bundle_export_cannot_use_an_open_workspace_file(workspace):
    log = Path(f"{workspace.recordings_path}-wal")
    with pytest.raises(VaultError, match="separate location"):
        workspace.export_bundle(log)
    assert not log.exists()


def test_relative_workspace_path_can_be_exported(tmp_path, host, monkeypatch):
    monkeypatch.chdir(tmp_path)
    workspace = Workspace.create(Path("relative.pint"), "portable passphrase")
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        store.start_session(host)
        workspace.export_bundle(Path("portable.zip"), store)
    assert (tmp_path / "portable.zip").exists()


def test_deeply_nested_malformed_workspace_is_reported(tmp_path):
    path = tmp_path / "nested.pint"
    path.write_text("[" * 2000 + "0" + "]" * 2000)
    with pytest.raises(VaultError):
        Workspace.open(path, "password")


def test_import_rejects_recordings_from_another_workspace(workspace, tmp_path, host):
    other = tmp_path / "foreign.sqlite"
    with RecordStore(other, os.urandom(32)) as store:
        store.start_session(host)
    bundle = tmp_path / "mismatch.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.write(workspace.path, "workspace.pint")
        archive.write(other, "sessions.sqlite")
    destination = tmp_path / "restored.pint"
    with pytest.raises(VaultError, match="do not belong"):
        Workspace.import_bundle(bundle, destination, "a long test workspace passphrase")
    assert not destination.exists()
    assert not destination.with_suffix(".sessions.sqlite").exists()


def test_failed_atomic_save_preserves_previous_workspace(workspace, monkeypatch):
    import pint_terminal.vault as vault
    previous = workspace.path.read_bytes()
    def fail_replace(*_):
        raise OSError("simulated disk failure")
    monkeypatch.setattr(vault.os, "replace", fail_replace)
    with pytest.raises(VaultError, match="could not be saved"):
        workspace.save()
    assert workspace.path.read_bytes() == previous
    assert not list(workspace.path.parent.glob(f".{workspace.path.name}.*"))
