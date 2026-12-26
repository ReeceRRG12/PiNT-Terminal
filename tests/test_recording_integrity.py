"""Portable recordings must have the contiguous rows required by the reader."""

import zipfile

import pytest

from pint_terminal.models import Host
from pint_terminal.recordings import RecordingError, RecordStore
from pint_terminal.vault import VaultError, Workspace


PASSPHRASE = "synthetic recording test"


@pytest.fixture(params=["outputs", "events", "lines"])
def incomplete_workspace(request, tmp_path):
    workspace = Workspace.create(tmp_path / "devices.pint", PASSPHRASE)
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        sessions = [store.start_session(Host(name=name, address="192.0.2.1"))
                    for name in ("Complete", "Missing first", "Missing middle", "Empty")]
        for text in "abc":
            for session_id in sessions[:3]:
                store.append_output(session_id, text)
                store.event(session_id, text)
                store.append_lines(session_id, [([(text,)], False, False)])
        with store._operation(write=True) as connection:
            connection.executemany(f"DELETE FROM {request.param} WHERE session_id=? AND position=?",
                                   [(sessions[1], 0), (sessions[2], 1)])
    return workspace, sessions


def test_export_names_only_incomplete_recordings_and_preserves_the_originals(incomplete_workspace, tmp_path):
    workspace, (complete, first, middle, empty) = incomplete_workspace
    with RecordStore(workspace.recordings_path, workspace.key) as store:
        assert store.damaged_sessions() == {first, middle}
        with pytest.raises(RecordingError, match="damaged"):
            store.verify()
        bundle = workspace.export_bundle(tmp_path / "backup.pintbundle", store)
        assert {session["name"] for session in workspace.left_out_recordings} == {"Missing first", "Missing middle"}
        assert {session["id"] for session in store.list_sessions()} == {complete, first, middle, empty}

    restored = Workspace.import_bundle(bundle, tmp_path / "restored.pint", PASSPHRASE)
    with RecordStore(restored.recordings_path, restored.key) as store:
        assert {session["id"] for session in store.list_sessions()} == {complete, empty}
        assert store.read_output(complete) == list("abc")
        assert [event["text"] for event in store.read_events(complete)] == list("abc")
        assert [line[0]["data"] for line in store.read_lines(complete, 0, 3)] == list("abc")


def test_import_rejects_an_existing_bundle_with_missing_rows(incomplete_workspace, tmp_path):
    workspace, _ = incomplete_workspace
    # Earlier exports could include a gap even when every surviving row was readable.
    bundle = tmp_path / "old.pintbundle"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.write(workspace.path, "workspace.pint")
        archive.write(workspace.recordings_path, "sessions.sqlite")
    destination = tmp_path / "import.pint"
    with pytest.raises(VaultError, match="recordings are damaged"):
        Workspace.import_bundle(bundle, destination, PASSPHRASE)
    assert not destination.exists()
    assert not destination.with_suffix(".sessions.sqlite").exists()
