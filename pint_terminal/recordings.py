"""Disk-backed, authenticated terminal output and rendered history.

Only remote output is recorded. Callers must never pass local input to this store.
SQLite retains opaque identifiers and ordering; all user content is encrypted.
"""

from __future__ import annotations

from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
from itertools import groupby
import json
from operator import itemgetter
import os
from pathlib import Path, PurePath
import sqlite3
import threading
from typing import Any, Iterable, Iterator
from urllib.parse import quote
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .models import Host


_PROOF = b"PiNT Terminal recordings v1"
_ROWS_PER_STEP = 2000
_WORTH_SHRINKING = 16 * 1024 * 1024
_TABLES = {"store_meta", "sessions", "outputs", "events", "lines"}
_SCHEMA = """
CREATE TABLE store_meta (name TEXT PRIMARY KEY, payload BLOB NOT NULL);
CREATE TABLE sessions (id TEXT PRIMARY KEY, payload BLOB NOT NULL);
CREATE TABLE outputs (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    position INTEGER NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY (session_id, position)
);
CREATE TABLE events (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    position INTEGER NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY (session_id, position)
);
CREATE TABLE lines (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    position INTEGER NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY (session_id, position)
);
PRAGMA user_version=1;
"""


_FIELDS = {
    "sessions": {"id", "name", "protocol", "address", "started", "ended", "status"},
    "events": {"time", "text"},
}
_CELL_DEFAULTS = {
    "fg": "default", "bg": "default", "bold": False, "italics": False, "underscore": False,
    "strikethrough": False, "reverse": False, "blink": False,
}
_STYLE = itemgetter(slice(1, None))
_encode_value = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode
_encode_context = json.JSONEncoder(separators=(",", ":")).encode


class RecordingError(RuntimeError):
    """Recording failed or an encrypted recording could not be authenticated."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _read_only_uri(path: PurePath) -> str:
    """Address a database for SQLite, which rejects the server name as_uri() gives a network path."""
    location = path.as_posix()
    return f"file://{'' if location.startswith('/') else '/'}{quote(location, safe='/:')}?mode=ro"


def _pack_cells(cells: list[tuple], wrapped: bool = False, continues: bool = False) -> list[dict[str, Any]]:
    """Store neighbouring cells of one style as a run, without default attributes.

    Each cell is its text, then its attributes in the order of _CELL_DEFAULTS.
    The result is still a list of objects, so earlier versions can verify and
    import it. They ignore the markers on rows that are parts of the same line.
    """
    result = []
    for style, group in groupby(cells, key=_STYLE):
        run = [cell[0] for cell in group]
        attributes = {key: value for (key, default), value in zip(_CELL_DEFAULTS.items(), style) if value != default}
        # Wide and combined characters need one entry per cell to keep columns.
        result.append({"run": "".join(run) if all(len(data) == 1 for data in run) else run, **attributes})
    if wrapped and result:
        result[-1]["wrap"] = True
    if continues and result:
        result[0]["cont"] = True
    return result


def _unpack_cells(stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cells = []
    for entry in stored:
        if "run" in entry:
            attributes = {key: entry.get(key, default) for key, default in _CELL_DEFAULTS.items()}
            cells.extend({"data": data, **attributes} for data in entry["run"])
            if entry.get("wrap"):
                cells[-1]["wrap"] = True
            if entry.get("cont"):
                cells[0]["cont"] = True
        else:
            cells.append(entry)
    return cells


class RecordStore:
    def __init__(self, path: str | Path, key: bytes, *, existing_only: bool = False):
        if not isinstance(key, bytes) or len(key) != 32:
            raise RecordingError("Recordings require the workspace encryption key.")
        self.path = Path(path)
        self._key = key
        self._cipher = AESGCM(key)
        self._columns: dict[str, int] = {}
        self._lock = threading.RLock()
        self._closed = False
        self._read_only = existing_only
        self._transaction_depth = 0
        self._connection: sqlite3.Connection | None = None
        self._folder: int | None = None
        try:
            if existing_only:
                self._connection = sqlite3.connect(_read_only_uri(self.path.absolute()), uri=True, check_same_thread=False, timeout=10)
            else:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                # Reserve a new file with restrictive permissions before SQLite writes.
                if not self.path.exists():
                    log = Path(f"{self.path}-wal")
                    if log.exists():
                        # SQLite would merge it into the new file, then delete it.
                        raise RecordingError(f"The recordings file is missing from {self.path.parent}. Put it back, "
                                             f"because its latest output is still there in {log.name}. If it is gone "
                                             f"for good, move {log.name} elsewhere and open the workspace again. "
                                             "Your saved devices are not affected.")
                    fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    os.close(fd)
                os.chmod(self.path, 0o600)
                self._connection = sqlite3.connect(self.path, check_same_thread=False, timeout=3)
                # Without this, WAL maps a file into memory, and losing the drive that
                # holds it would end the whole app. It has to come before the first read.
                self._connection.execute("PRAGMA locking_mode=EXCLUSIVE")
            self._connection.execute("PRAGMA trusted_schema=OFF")
            self._connection.execute("PRAGMA foreign_keys=ON")
            entries = self._connection.execute("SELECT name, type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
            if not entries and not existing_only:
                self._connection.executescript(_SCHEMA)
                self._connection.execute("INSERT INTO store_meta VALUES (?, ?)", ("proof", self._encrypt(_PROOF, b"proof")))
                self._connection.commit()
            else:
                tables = {name for name, kind in entries if kind == "table"}
                if tables != _TABLES or any(kind not in {"table", "index"} for _, kind in entries):
                    raise RecordingError("This is not a supported PiNT recordings database.")
                if self._connection.execute("PRAGMA user_version").fetchone()[0] != 1:
                    raise RecordingError("This recordings database version is unsupported.")
                row = self._connection.execute("SELECT payload FROM store_meta WHERE name='proof'").fetchone()
                if row is None or self._decrypt(row[0], b"proof") != _PROOF:
                    raise RecordingError("The recordings do not belong to this workspace.")
            if existing_only:
                self._connection.execute("PRAGMA query_only=ON")
            else:
                self._connection.execute("PRAGMA journal_mode=WAL")
                self._connection.execute("PRAGMA synchronous=FULL")
                # Otherwise deleted rows stay in the file until SQLite needs the space.
                self._connection.execute("PRAGMA secure_delete=ON")
                if os.stat in os.supports_dir_fd:  # Windows never lets an open file be moved.
                    with suppress(OSError):
                        self._folder = os.open(self.path.parent, os.O_RDONLY)
                    self._file = self._identity()
        except (OSError, sqlite3.Error, UnicodeError, InvalidTag, RecordingError) as exc:
            if self._connection is not None:
                self._connection.close()
            self._closed = True
            if isinstance(exc, RecordingError):
                raise
            if getattr(exc, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY:
                raise RecordingError("This workspace is already open in another copy of PiNT Terminal. Close it there first.") from exc
            raise RecordingError("The recordings could not be opened or authenticated.") from exc

    def _identity(self) -> tuple[int, int] | None:
        """Find the open file through its folder, so that renaming the folder changes nothing."""
        try:
            found = os.stat(self.path.name, dir_fd=self._folder)
        except OSError:
            return None
        return found.st_dev, found.st_ino

    def _encrypt(self, data: bytes, context: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._cipher.encrypt(nonce, data, b"pint-recordings-v1:" + context)

    def _decrypt(self, data: bytes, context: bytes) -> bytes:
        if not isinstance(data, bytes) or len(data) < 28:
            raise RecordingError("A recording is damaged.")
        try:
            return self._cipher.decrypt(data[:12], data[12:], b"pint-recordings-v1:" + context)
        except InvalidTag as exc:
            raise RecordingError("A recording could not be authenticated. It may have been damaged.") from exc

    @staticmethod
    def _context(table: str, session_id: str, position: int | None = None) -> bytes:
        return _encode_context([table, session_id, position]).encode("utf-8")

    def _pack(self, value: Any, context: bytes) -> bytes:
        return self._encrypt(_encode_value(value).encode("utf-8"), context)

    def _unpack(self, value: bytes, context: bytes) -> Any:
        return json.loads(self._decrypt(value, context))

    @contextmanager
    def _operation(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._closed or self._connection is None:
                raise RecordingError("The recordings store is closed.")
            if write and self._read_only:
                raise RecordingError("The recordings store is read-only.")
            if write and self._folder is not None and self._identity() != self._file:
                # SQLite would report success, but could not be given that output back.
                raise RecordingError(f"The recordings file is no longer at {self.path}. If it was moved, renamed or "
                                     "deleted, put it back, then close and open this workspace again.")
            try:
                yield self._connection
                if write and not self._transaction_depth:
                    self._connection.commit()
            except (sqlite3.Error, OSError, UnicodeError, json.JSONDecodeError) as exc:
                if write and not self._transaction_depth:
                    self._connection.rollback()
                raise RecordingError("The recording operation failed. Check the file and available disk space.") from exc
            except BaseException:
                if write and not self._transaction_depth:
                    self._connection.rollback()
                raise

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Commit one received output chunk and its history rows together.

        The re-entrant lock keeps a batch on one thread. SQLite still fsyncs each
        completed batch, rather than every rendered row within that batch.
        """
        with self._operation(write=True) as connection:
            if not self._transaction_depth:
                connection.execute("BEGIN IMMEDIATE")
            self._transaction_depth += 1
            try:
                yield
            finally:
                self._transaction_depth -= 1

    @staticmethod
    def _page(start: int, limit: int) -> None:
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            raise ValueError("The page position must be a non-negative integer.")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 0 <= limit <= 10000:
            raise ValueError("The page size must be between 0 and 10000.")

    @staticmethod
    def _require_session(connection: sqlite3.Connection, session_id: str) -> None:
        if connection.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is None:
            raise RecordingError("The recording session does not exist.")

    def start_session(self, host: Host) -> str:
        host.validate()
        session_id = str(uuid4())
        metadata = {
            "id": session_id, "name": host.name, "protocol": host.protocol,
            "address": host.address, "started": _now(), "ended": None, "status": "connecting",
        }
        with self._operation(write=True) as connection:
            connection.execute("INSERT INTO sessions VALUES (?, ?)", (session_id, self._pack(metadata, self._context("sessions", session_id))))
        return session_id

    def _append(self, table: str, session_id: str, value: Any, *, raw: bool = False) -> int:
        if table not in {"outputs", "events", "lines"}:
            raise ValueError("Invalid recording section.")
        with self._operation(write=True) as connection:
            self._require_session(connection, session_id)
            position = connection.execute(f"SELECT COALESCE(MAX(position), -1) + 1 FROM {table} WHERE session_id=?", (session_id,)).fetchone()[0]
            context = self._context(table, session_id, position)
            payload = self._encrypt(value.encode("utf-8"), context) if raw else self._pack(value, context)
            connection.execute(f"INSERT INTO {table} VALUES (?, ?, ?)", (session_id, position, payload))
        return position

    def append_output(self, session_id: str, data: str, columns: int | None = None) -> None:
        """Save remote output, with the terminal width whenever that has changed."""
        if not isinstance(data, str):
            raise ValueError("Terminal output must be text.")
        if not data:
            return
        if columns is None or columns == self._columns.get(session_id):
            self._append("outputs", session_id, data, raw=True)
            return
        with self.transaction():
            position = self._append("outputs", session_id, data, raw=True)
            with self._metadata(session_id) as metadata:
                metadata.setdefault("widths", []).append([position, columns])
        self._columns[session_id] = columns

    def widths(self, session_id: str) -> dict[int, int]:
        """Each output position where the terminal width changed. Older recordings have none."""
        with self._operation() as connection:
            self._require_session(connection, session_id)
            payload = connection.execute("SELECT payload FROM sessions WHERE id=?", (session_id,)).fetchone()[0]
            try:
                return dict(self._unpack(payload, self._context("sessions", session_id)).get("widths", []))
            except RecordingError:
                return {}  # The output may still be readable without its details.

    def event(self, session_id: str, text: str) -> None:
        if not isinstance(text, str):
            raise ValueError("A recording event must be text.")
        self._append("events", session_id, {"time": _now(), "text": text})

    @contextmanager
    def _metadata(self, session_id: str) -> Iterator[dict[str, Any]]:
        """Change the encrypted details of a session."""
        with self._operation(write=True) as connection:
            self._require_session(connection, session_id)
            row = connection.execute("SELECT payload FROM sessions WHERE id=?", (session_id,)).fetchone()
            context = self._context("sessions", session_id)
            metadata = self._unpack(row[0], context)
            yield metadata
            connection.execute("UPDATE sessions SET payload=? WHERE id=?", (self._pack(metadata, context), session_id))

    def set_session_status(self, session_id: str, status: str) -> None:
        """Update a live session, clearing an earlier end time on reconnect."""
        if not isinstance(status, str) or not status:
            raise ValueError("A session status is required.")
        with self._metadata(session_id) as metadata:
            metadata.update(ended=None, status=status)

    def finish_session(self, session_id: str, status: str) -> None:
        """Save how and when a session ended. Closing its tab later changes neither."""
        if not isinstance(status, str) or not status:
            raise ValueError("A session status is required.")
        with self._metadata(session_id) as metadata:
            if metadata["ended"] is None:
                metadata.update(ended=_now(), status=status)

    def list_sessions(self) -> list[dict[str, Any]]:
        """List the newest recordings first, then any whose details are damaged."""
        sessions = []
        with self._operation() as connection:
            for session_id, payload in connection.execute("SELECT id, payload FROM sessions"):
                try:
                    sessions.append(self._unpack(payload, self._context("sessions", session_id)))
                except RecordingError:
                    sessions.append({"id": session_id, "name": "Damaged recording", "protocol": "", "address": "",
                                     "started": "", "ended": None, "status": "Details could not be read"})
        return sorted(sessions, key=lambda session: session["started"], reverse=True)

    def delete_sessions(self, session_ids: Iterable[str], *, shrink: bool = True) -> None:
        """Delete recordings for good, so that nothing of them is left in the file or its log.

        Small steps let live sessions keep saving, and need only a few megabytes of free disk space.
        """
        pending = list(session_ids)
        try:
            while pending:
                with self.transaction():
                    self._delete_step(pending)
        finally:
            self._reclaim(shrink)

    def _delete_step(self, pending: list[str]) -> None:
        """Delete many small recordings or part of a large one, removing each finished one from the list."""
        room = _ROWS_PER_STEP
        while pending and room > 0:
            session_id = pending[0]
            # Output takes more space than other rows.
            for table, weight in (("lines", 1), ("outputs", 10), ("events", 1)):
                limit = max(1, room // weight)
                # The newest rows go first, so an interruption never leaves a gap.
                removed = self._connection.execute(
                    f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE session_id=? "
                    "ORDER BY position DESC LIMIT ?)", (session_id, limit)).rowcount
                room -= removed * weight
                if removed == limit:
                    # If the next step never happens, the list says why the recording is incomplete.
                    with suppress(RecordingError), self._metadata(session_id) as metadata:
                        metadata["status"] = "Partly deleted"
                    return
            self._connection.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self._columns.pop(session_id, None)
            pending.pop(0)
            room -= 1

    def _reclaim(self, shrink: bool) -> None:
        """Clear the log, which can still hold deleted rows, then shrink a file with a lot of unused space."""
        with self._operation(write=True) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            size, pages, free = (connection.execute(f"PRAGMA {name}").fetchone()[0]
                                 for name in ("page_size", "page_count", "freelist_count"))
            if shrink and free * size >= _WORTH_SHRINKING and free * 10 >= pages:
                # This needs free disk space. Without it, new recordings reuse the gaps.
                with suppress(sqlite3.Error):
                    connection.execute("VACUUM")
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def _count(self, table: str, session_id: str) -> int:
        with self._operation() as connection:
            self._require_session(connection, session_id)
            return connection.execute(f"SELECT COUNT(*) FROM {table} WHERE session_id=?", (session_id,)).fetchone()[0]

    def output_count(self, session_id: str) -> int:
        return self._count("outputs", session_id)

    def line_count(self, session_id: str) -> int:
        return self._count("lines", session_id)

    def _read(self, table: str, session_id: str, start: int, limit: int, *, raw: bool = False) -> list[Any]:
        self._page(start, limit)
        with self._operation() as connection:
            self._require_session(connection, session_id)
            rows = connection.execute(f"SELECT position, payload FROM {table} WHERE session_id=? AND position>=? ORDER BY position LIMIT ?", (session_id, start, limit))
            result = []
            for number, (position, payload) in enumerate(rows, start):
                if position != number:
                    raise RecordingError("Part of this recording is missing. The recordings file may have been damaged.")
                context = self._context(table, session_id, position)
                result.append(self._decrypt(payload, context).decode("utf-8") if raw else self._unpack(payload, context))
            return result

    def read_output(self, session_id: str, offset: int = 0, limit: int = 200) -> list[str]:
        return self._read("outputs", session_id, offset, limit, raw=True)

    def read_events(self, session_id: str, offset: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        return self._read("events", session_id, offset, limit)

    def append_lines(self, session_id: str, rows: list[tuple[list[tuple], bool, bool]]) -> None:
        """Save rows that have left the terminal: the cells, and whether each runs on to or from its neighbour."""
        with self._operation(write=True) as connection:
            self._require_session(connection, session_id)
            position = connection.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM lines WHERE session_id=?", (session_id,)).fetchone()[0]
            connection.executemany("INSERT INTO lines VALUES (?, ?, ?)", (
                (session_id, number, self._pack(_pack_cells(*row), self._context("lines", session_id, number)))
                for number, row in enumerate(rows, position)))

    def read_lines(self, session_id: str, start: int, limit: int) -> list[list[dict[str, Any]]]:
        return [_unpack_cells(line) for line in self._read("lines", session_id, start, limit)]

    def _readable(self, table: str, session_id: str, position: int | None, payload: bytes) -> bool:
        try:
            data = self._decrypt(payload, self._context(table, session_id, position))
            if table == "outputs":
                data.decode("utf-8")
                return True
            value = json.loads(data)
        except (RecordingError, ValueError):
            return False
        if table == "lines":
            return isinstance(value, list) and all(isinstance(cell, dict) for cell in value)
        return isinstance(value, dict) and _FIELDS[table] <= value.keys() and value.get("id", session_id) == session_id

    def damaged_sessions(self) -> set[str]:
        """Check row order and authenticate each recording without loading its history into memory."""
        with self._operation() as connection:
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok" or connection.execute("PRAGMA foreign_key_check").fetchone():
                raise RecordingError("The recordings database is damaged.")
            damaged = {session_id for session_id, payload in connection.execute("SELECT id, payload FROM sessions")
                       if not self._readable("sessions", session_id, None, payload)}
            for table in ("outputs", "events", "lines"):
                # The primary key gives the same order as _read. Even when every
                # surviving row is readable, its position can reveal a missing one.
                rows = connection.execute(f"SELECT session_id, position, payload FROM {table} ORDER BY session_id, position")
                for session_id, entries in groupby(rows, key=itemgetter(0)):
                    if session_id in damaged:
                        continue
                    for expected, (_, position, payload) in enumerate(entries):
                        if position != expected or not self._readable(table, session_id, position, payload):
                            damaged.add(session_id)
                            break
        return damaged

    def verify(self) -> None:
        if self.damaged_sessions():
            raise RecordingError("A recording is damaged.")

    def copy_to(self, path: str | Path) -> list[dict[str, Any]]:
        """Copy every recording that can be read to a new database. Returns those left out."""
        with self._operation() as connection, closing(sqlite3.connect(path)) as target:
            connection.backup(target)
            # A damaged index would hide output that is still there.
            target.execute("REINDEX")
        with RecordStore(path, self._key) as copy:
            damaged = copy.damaged_sessions()
            left_out = [session for session in copy.list_sessions() if session["id"] in damaged]
            copy.delete_sessions(damaged)
        return left_out

    def close(self) -> None:
        with self._lock:
            if not self._closed and self._connection is not None:
                try:
                    self._connection.close()
                except sqlite3.Error as exc:
                    raise RecordingError("The recordings store could not be closed.") from exc
                finally:
                    self._closed = True
                    if self._folder is not None:
                        os.close(self._folder)
                        self._folder = None

    def __enter__(self) -> RecordStore:
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()
