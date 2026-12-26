"""Incremental plain-text rendering of a CLI recording.

This is a readable line transcript, not a full-screen terminal replay. Editing
controls affect the unfinished line; completed lines are retained in time order.
"""

from __future__ import annotations

from copy import copy
import re

from wcwidth import wcwidth


# These always take one column, so any number of them can be drawn at once.
_NARROW = "[ -~\xa1-\xac\xae-\u02ff\u2500-\u257f]"
_LINES = re.compile(f"(?:{_NARROW}{{0,1000}}\r?\n)+")
_TEXT = re.compile(f"({_NARROW}+)|[^\x00-\x1f\x7f-\x9f]")
_COLOUR = re.compile("\x1b\\[[0-9;]*m")


class TranscriptRenderer:
    """Interpret line editing while keeping escape and unfinished-line state bounded.

    Call ``drain`` after each stored output chunk. It returns completed lines,
    including their newlines. ``current_line`` is the edited, unfinished tail.
    Feeding a later chunk continues any escape sequence or line begun earlier.
    A visible marker identifies printable text omitted by preview safety limits.

    Once the terminal width is known, a line that wrapped is edited row by row, as
    the device did, but still becomes one line. Without a width, which is not saved
    in older recordings, the whole line is treated as one row.
    """

    MAX_COLUMNS = 16384
    MAX_CONTROL = 1024
    MAX_CELL_CODEPOINTS = 64
    TRUNCATION_MARKER = " [line truncated in preview]"
    CONTINUATION_MARKER = " [line continues below]"

    def __init__(self):
        self._cells: list[str | None] = []
        self._column = 0
        self._saved_column = 0
        # The terminal width, and the width of each row of this line, or 0 for a single row.
        self._columns = self._width = 0
        self._limit = self.MAX_COLUMNS
        # A full row leaves the cursor on its last character until another arrives.
        self._pending = False
        # Text drawn from here on belongs to a new line.
        self._split: int | None = None
        self._last_drawn = ""
        # Shells turn bracketed paste on while a command is typed, and off before it runs.
        self._typing = False
        # Set by an absolute position, which full-screen programs use and shells don't.
        self._positioned = False
        self._truncated_at: int | None = None
        self._completed: list[str] = []
        self._state = "text"
        self._control = ""
        self._discard_control = False
        self._string_is_osc = False

    def copy(self) -> TranscriptRenderer:
        """Take a snapshot from which rendering can resume later."""
        result = copy(self)
        result._cells = self._cells[:]
        result._completed = self._completed[:]
        return result

    @property
    def current_line(self) -> str:
        # None marks the second display column of a wide character.
        line = "".join(filter(None, self._cells)).rstrip(" ")
        return line + (self.TRUNCATION_MARKER if self._truncated_at is not None else "")

    def drain(self) -> str:
        result = "".join(self._completed)
        self._completed.clear()
        return result

    def _row(self) -> tuple[int, int]:
        """Where the cursor's row starts and ends in the line."""
        if not self._width:
            return 0, self.MAX_COLUMNS
        start = (self._column - self._pending) // self._width * self._width
        return start, start + self._width

    def _move(self, column: int):
        self._column, self._pending = column, False
        if self._split is not None and column < self._split:
            self._split = None

    def _blank_from(self, column: int) -> bool:
        return not "".join(filter(None, self._cells[column:])).strip(" ")

    def _newline(self):
        if self._width and not self._positioned:
            if self._split is not None:
                self._start_line(self._split)
            end = self._row()[1]
            if len(self._cells) > end:
                # Shells move down to the rest of a wrapped line like this. If they
                # have erased it, this can also be the end of the line.
                if self._blank_from(end):
                    self._split = end
                self._column += self._width
                return
        self._completed.append(self.current_line + "\n")
        self._cells.clear()
        self._column = 0
        self._width = self._columns
        self._pending = self._positioned = False
        self._split = self._truncated_at = None

    def _start_line(self, start: int, marker: str = ""):
        """Complete the rows above this one, which begins another line."""
        rest = self._cells[start:]
        del self._cells[start:]
        self._completed.append(self.current_line + marker + "\n")
        self._cells = rest
        self._column -= start
        self._saved_column = max(0, self._saved_column - start)
        self._split = self._truncated_at = None

    def _mark_truncated(self, column: int):
        self._truncated_at = column if self._truncated_at is None else min(self._truncated_at, column)

    def _clear_cell(self, column: int):
        if column >= len(self._cells):
            return
        if self._cells[column] is None and column:
            self._cells[column - 1] = " "
        elif column + 1 < len(self._cells) and self._cells[column + 1] is None:
            self._cells[column + 1] = " "
        self._cells[column] = " "

    def _put(self, cells):
        """Replace the cells at the cursor, never leaving half a wide character."""
        line, start, end = self._cells, self._column, self._column + len(cells)
        if start > len(line):
            line.extend(" " * (start - len(line)))
        elif 0 < start < len(line) and line[start] is None:
            line[start - 1] = " "
        if end < len(line) and line[end] is None:
            line[end] = " "
        line[start:end] = cells
        self._column = end
        self._pending = self._width > 0 and end % self._width == 0

    def _draw_narrow(self, text: str):
        if self._split is not None and not text.isspace():
            self._start_line(self._split)
        self._last_drawn = text[-1]
        while text:
            part = text[:max(0, self._limit - self._column)]
            text = text[len(part):]
            if part:
                self._put(part)
            if text and not self._width:
                self._mark_truncated(self._column)
                return
            if text:
                self._start_line(self._limit, self.CONTINUATION_MARKER)

    def _draw(self, char: str):
        width = wcwidth(char)
        if width < 0:
            return
        if width == 0:
            column = min(self._column, len(self._cells)) - 1
            if column >= 0 and self._cells[column] is None:
                column -= 1
            if column >= 0:
                if len(self._cells[column] or "") < self.MAX_CELL_CODEPOINTS:
                    self._cells[column] += char
                else:
                    self._mark_truncated(column)
            return
        if self._split is not None:
            self._start_line(self._split)
        self._last_drawn = char
        if self._width and width == 2 and self._column % self._width == self._width - 1:
            self._put([""])  # It does not fit, so it goes on the next row.
        if self._column + width > self._limit:
            if not self._width:
                self._mark_truncated(self._column)
                self._column = self.MAX_COLUMNS
                return
            self._start_line(self._limit, self.CONTINUATION_MARKER)
        self._put([char, None] if width == 2 else [char])

    def _plain(self, char: str):
        if char == "\n":
            self._newline()
        elif char == "\r":
            self._move(self._row()[0])
        elif char == "\b":
            # Only a device that does not know the width steps back over the edge of a
            # row. It will edit and end the rest of this line as if it were one row.
            if self._column and self._width and self._column % self._width == 0:
                self._width = 0
            self._move(max(0, self._column - 1))
        elif char == "\t" and not self._pending:
            start, end = self._row()
            self._move(min(end - bool(self._width), start + ((self._column - start) // 8 + 1) * 8))

    def _erase(self, start: int, end: int):
        for column in range(max(0, start), min(end, len(self._cells))):
            self._clear_cell(column)

    def _csi(self, command: str):
        if self._discard_control:
            return
        if command in "hl" and self._control == "?2004":
            self._typing = command == "h"
            return
        # Only ordinary numeric parameters belong to these line-edit controls.
        # Private modes, styles and intermediates must never become visible text.
        parts = self._control.split(";")
        if len(parts) > 16 or any(part and (not part.isascii() or not part.isdigit()) for part in parts):
            return
        first = min(self.MAX_COLUMNS, int(parts[0] or "0")) if len(parts[0]) < 6 else self.MAX_COLUMNS
        count = first or 1
        start, end = self._row()
        column, last = self._column - self._pending, end - bool(self._width)
        if command == "J":
            self._positioned = False  # A shell also moves to the top when it clears the screen.
        if command in ("C", "a"):
            self._move(min(last, column + count))
        elif command == "D":
            self._move(max(start, column - count))
        elif command in ("G", "`"):
            self._move(min(last, start + count - 1))
        elif command in ("H", "f"):
            # A readable transcript has no prior screen rows to reposition into.
            target = parts[1] if len(parts) > 1 else ""
            target = int(target or "1") - 1 if len(target) < 6 else self.MAX_COLUMNS
            self._move(max(0, min(last - start, target)))
            self._positioned = True
        elif command in ("A", "B", "E", "F"):
            if self._width:
                above, below = start // self._width, max(0, len(self._cells) - 1 - start) // self._width
                self._move(column + self._width * (min(count, below) if command in "BE" else -min(count, above)))
                landing = self._row()[0]
                if command in "BE" and below and not self._typing and self._blank_from(landing):
                    self._split = landing  # zsh leaves a shortened line like this.
            if command in "EF":
                self._move(self._row()[0])
        elif command == "J" and self._width and first == 0:
            # zsh clears a blank row before its prompt if the last output had no newline.
            if start and column == start and self._split is None and self._blank_from(start):
                self._split = start
            self._erase(self._column, self._column + 1)
            del self._cells[self._column:]
        elif command == "K":
            if first == 0:
                self._erase(self._column, end)
                # Erasing the omitted tail also removes its preview warning.
                if self._truncated_at is not None and self._column <= self._truncated_at:
                    self._truncated_at = None
            elif first == 1:
                self._erase(start, column + 1)
            elif first == 2:
                self._truncated_at = None
                if self._width:
                    self._erase(start, end)
                    if start and self._split is None:
                        self._split = start  # fish clears the row before its prompt like this.
                else:
                    self._cells.clear()
        elif command == "X":
            self._erase(self._column, min(end, self._column + count))
        elif command == "P":
            count = min(count, end - self._column)
            self._erase(self._column, self._column + count)
            if len(self._cells) > end:
                self._cells[end:end] = [" "] * count
            del self._cells[self._column:self._column + count]
        elif command == "@" and self._column < min(end, len(self._cells)):
            count = min(count, end - self._column)
            if self._cells[self._column] is None:
                self._clear_cell(self._column)
            self._cells[self._column:self._column] = [" "] * count
            if len(self._cells) > end and self._cells[end] is None:
                self._clear_cell(end)
            del self._cells[end:end + count]
        elif command == "b" and self._last_drawn:
            repeated = self._last_drawn * min(count, self._width or 512)
            if _TEXT.match(repeated)[1]:
                self._draw_narrow(repeated)
            else:
                for char in repeated:
                    self._draw(char)
        elif command == "s":
            self._saved_column = self._column
        elif command == "u":
            self._move(self._saved_column)
            self._positioned = False

    def feed(self, text: str, columns: int | None = None) -> None:
        """Read more output, with the terminal width if it is new or has changed."""
        if columns:
            self._columns = self._width = columns
            self._pending = False
            self._limit = max(columns, self.MAX_COLUMNS // columns * columns)
        position = 0
        while position < len(text):
            match = None
            if self._state == "text":
                if not (self._cells or self._column or self._truncated_at) and (match := _LINES.match(text, position)):
                    # Most output is whole lines that need no editing.
                    lines = match[0].replace("\r\n", "\n").split("\n")
                    self._completed.append("\n".join([line.rstrip(" ") for line in lines]))
                    self._width, self._positioned = self._columns, False
                    if drawn := match[0].rstrip("\r\n"):
                        self._last_drawn = drawn[-1]
                elif match := _TEXT.match(text, position):
                    if match[1]:
                        self._draw_narrow(match[1])
                    else:
                        self._draw(match[0])
                else:
                    match = _COLOUR.match(text, position)
            if match:
                position = match.end()
            else:
                self._interpret(text[position])
                position += 1

    def _interpret(self, char: str):
        state = self._state
        if state in ("string", "string_escape"):
            if char == "\x9c" or (self._string_is_osc and char == "\x07") or (state == "string_escape" and char == "\\"):
                self._state = "text"
            elif char in ("\x18", "\x1a"):
                self._state = "text"
            else:
                self._state = "string_escape" if char == "\x1b" else "string"
        elif char == "\x1b":
            self._state = "escape"
        elif char == "\x9b":
            self._state, self._control, self._discard_control = "csi", "", False
        elif char in ("\x90", "\x98", "\x9d", "\x9e", "\x9f"):
            self._state, self._string_is_osc = "string", char == "\x9d"
        elif state == "escape":
            self._state = "text"
            if char == "[":
                self._state, self._control, self._discard_control = "csi", "", False
            elif char in ("]", "P", "X", "^", "_"):
                self._state, self._string_is_osc = "string", char == "]"
            elif " " <= char <= "/":
                self._state = "escape_intermediate"
            elif char == "7":
                self._saved_column = self._column
            elif char == "8":
                self._move(self._saved_column)
                self._positioned = False
            elif char in ("D", "E"):
                self._newline()
            elif char == "c":
                self._cells.clear()
                self._last_drawn = ""
                self._saved_column = 0
                self._width = self._columns
                self._truncated_at = None
                self._positioned = False
                self._move(0)
        elif state == "escape_intermediate":
            if not " " <= char <= "/":
                self._state = "text"
        elif state == "csi":
            if "@" <= char <= "~":
                self._csi(char)
                self._state, self._control = "text", ""
            elif char in ("\x18", "\x1a") or ord(char) > 126:
                self._state, self._control = "text", ""
            elif ord(char) < 32:
                self._plain(char)
            elif not self._discard_control:
                if len(self._control) < self.MAX_CONTROL:
                    self._control += char
                else:
                    self._control, self._discard_control = "", True
        else:
            self._plain(char)
