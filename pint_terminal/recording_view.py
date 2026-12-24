"""Selection and incremental search across a paged, encrypted recording."""
from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QTextCursor
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from .recordings import RecordingError
from .transcript import TranscriptRenderer


def text_position(text, qt_position):
    """Qt cursor positions count UTF-16 units, rather than Python characters."""
    return len(text.encode("utf-16-le")[:qt_position * 2].decode("utf-16-le"))


def qt_position(text, position):
    return len(text[:position].encode("utf-16-le")) // 2


def read_chunks(store, session_id, offset, limit=100):
    """Read output, each chunk with the terminal width if it changed there."""
    chunks, widths = store.read_output(session_id, offset, limit), store.widths(session_id)
    return [(chunk, widths.get(position)) for position, chunk in enumerate(chunks, offset)]


class RecordingView(QPlainTextEdit):
    find_requested = Signal()
    status = Signal(str)
    match_found = Signal(int, str, int, int)

    @staticmethod
    def search_archive(store, sessions, query):
        """Yield None between chunks, then each session's index, first match and whether it is damaged."""
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        for index, session_id in enumerate(sessions):
            try:
                snippet = yield from RecordingView._search_session(store, session_id, pattern)
            except RecordingError:
                yield index, None, True
            else:
                yield index, snippet, False

    @staticmethod
    def _search_session(store, session_id, pattern):
        renderer = TranscriptRenderer()
        count = store.output_count(session_id)
        for offset in range(0, count, 100):
            chunks = read_chunks(store, session_id, offset, min(100, count - offset))
            for position, (chunk, columns) in enumerate(chunks, offset + 1):
                renderer.feed(chunk, columns)
                # Search finished lines only. A later chunk may overwrite the
                # unfinished line, even across a storage page boundary.
                text = renderer.drain()
                if position == count:
                    text += renderer.current_line
                match = pattern.search(text)
                if match:
                    start = max(text.rfind("\n", 0, match.start()) + 1, match.start() - 22)
                    snippet = text[start:start + 128].partition("\n")[0]
                    return snippet if not start or text[start - 1] == "\n" else "…" + snippet
                yield None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.store = None
        self.session_id = None
        self.offset = self.count = 0
        self.all_selected = False
        self._task = None
        self._selecting = False
        self._page_states = {}
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._advance)
        self.selectionChanged.connect(self._selection_changed)

    def set_record(self, store, session_id, offset, count):
        self.cancel_operation()
        if (store, session_id) != (self.store, self.session_id):
            self._page_states = {}
        self.store, self.session_id = store, session_id
        self.offset, self.count = offset, count
        self.all_selected = False

    @property
    def busy(self):
        return self._task is not None

    def render_page(self, offset):
        """Render one page, resuming from the nearest earlier page already seen.

        An unfinished line or control sequence can cross a page boundary, so a
        page cannot be rendered alone. Recorded output is only ever appended,
        which keeps saved states valid.
        """
        start = max((page for page in self._page_states if page <= offset), default=0)
        renderer = self._page_states[start].copy() if start in self._page_states else TranscriptRenderer()
        for page in range(start, offset, 100):
            for chunk, columns in read_chunks(self.store, self.session_id, page, min(100, offset - page)):
                renderer.feed(chunk, columns)
                renderer.drain()
            self._page_states[page + 100] = renderer.copy()
        output = []
        chunks = read_chunks(self.store, self.session_id, offset)
        for chunk, columns in chunks:
            renderer.feed(chunk, columns)
            output.append(renderer.drain())
        output.append(renderer.current_line)
        if len(chunks) == 100:
            self._page_states[offset + 100] = renderer
        return "".join(output)

    def cancel_operation(self):
        self._timer.stop()
        self._task = None

    def _selection_changed(self):
        if not self._selecting:
            self.all_selected = False

    def selectAll(self):
        self.cancel_operation()
        self._selecting = True
        try:
            super().selectAll()
            self.all_selected = bool(self.session_id)
        finally:
            self._selecting = False
        if self.all_selected:
            self.status.emit("Entire recording selected. Copy includes every page.")
        self.setFocus()

    def copy(self):
        self.cancel_operation()
        if not self.all_selected:
            return super().copy()
        self.status.emit("Preparing the entire recording for the clipboard…")
        self._task = self._copy_recording()
        self._timer.start()

    def _copy_recording(self):
        renderer, output = TranscriptRenderer(), []
        # Clipboard content necessarily occupies memory, but reads and rendering
        # remain incremental and no decrypted temporary file is written.
        count = self.store.output_count(self.session_id)
        for offset in range(0, count, 100):
            for chunk, columns in read_chunks(self.store, self.session_id, offset, min(100, count - offset)):
                renderer.feed(chunk, columns)
                output.append(renderer.drain())
                yield
        output.append(renderer.current_line)
        QApplication.clipboard().setText("".join(output))
        self.status.emit("Entire recording copied.")

    def find_text(self, query, backwards=False):
        self.cancel_operation()
        if not query or not self.session_id:
            self.status.emit("Enter text to find." if self.session_id else "Select a recording first.")
            return
        cursor = self.textCursor()
        position = cursor.selectionStart() if backwards else cursor.selectionEnd()
        anchor = (self.offset, text_position(self.toPlainText(), position))
        self.all_selected = False
        self.status.emit("Searching the entire recording…")
        self._task = self._search_recording(query, backwards, anchor)
        self._timer.start()

    def _search_recording(self, query, backwards, anchor):
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        renderer = TranscriptRenderer()
        count = self.store.output_count(self.session_id)
        candidate = fallback = None
        for offset in range(0, count, 100):
            completed = []
            self._page_states.setdefault(offset, renderer.copy())
            for chunk, columns in read_chunks(self.store, self.session_id, offset, min(100, count - offset)):
                renderer.feed(chunk, columns)
                completed.append(renderer.drain())
                yield
            text = "".join(completed)
            # An unfinished line can still be edited by a later chunk. Search
            # it only once complete, or at the actual end of this snapshot.
            if offset + 100 >= count:
                text += renderer.current_line
            for match in pattern.finditer(text):
                result = (offset, text, match.start(), match.end())
                location = (offset, match.start())
                if backwards:
                    fallback = result
                    if location < anchor:
                        candidate = result
                else:
                    if fallback is None:
                        fallback = result
                    if location >= anchor:
                        self.match_found.emit(*result)
                        self.status.emit("Match found.")
                        return
            yield
        result = candidate or fallback
        if result:
            self.match_found.emit(*result)
            self.status.emit("Wrapped to the last match." if backwards and not candidate else
                             "Match found." if backwards else "Wrapped to the first match.")
        else:
            self.status.emit("No matches in this recording.")

    def _advance(self):
        task = self._task
        if task is None:
            return
        try:
            next(task)
        except StopIteration:
            if self._task is task:
                self.cancel_operation()
        except Exception as exc:
            self.cancel_operation()
            self.status.emit(f"Recording operation failed: {exc}")

    def show_match(self, offset, text, start, end):
        # The search already reconstructed this page. Avoid rereading the entire
        # prefix synchronously merely to display a match late in the archive.
        self.offset = offset
        self.setPlainText(text)
        cursor = self.textCursor()
        cursor.setPosition(qt_position(text, start))
        cursor.setPosition(qt_position(text, end), QTextCursor.KeepAnchor)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and any(event.matches(key) for key in
                (QKeySequence.SelectAll, QKeySequence.Find, QKeySequence.Copy)):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self._task is not None:
            self.cancel_operation()
            self.status.emit("Recording operation cancelled.")
            event.accept()
            return
        for key, callback in ((QKeySequence.SelectAll, self.selectAll),
                              (QKeySequence.Find, self.find_requested.emit),
                              (QKeySequence.Copy, self.copy)):
            if event.matches(key):
                callback()
                event.accept()
                return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        # Use our full-recording actions instead of QPlainTextEdit's page-only
        # versions. Qt keeps these stable object names across translations.
        for action in menu.actions():
            name = action.objectName()
            if name in ("edit-copy", "select-all"):
                action.triggered.disconnect()
                action.triggered.connect(self.copy if name == "edit-copy" else self.selectAll)
                if name == "select-all":
                    action.setEnabled(bool(self.session_id))
                elif self.all_selected:
                    action.setEnabled(True)
        menu.addSeparator()
        menu.addAction("Find…", self.find_requested.emit)
        menu.exec(event.globalPos())
        menu.deleteLater()
