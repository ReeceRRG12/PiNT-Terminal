"""Native terminal rendering with a fixed active screen and disk-backed history."""

from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from collections import defaultdict
import re
import sys
import time
from typing import Callable
import unicodedata

import pyte
from pyte import modes
from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QKeyEvent, QKeySequence, QPainter, qGray
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QMenu
from wcwidth import wcwidth

from .theme import current_theme


ANSI_COLOURS = {
    "black": "#17212F", "red": "#F07886", "green": "#78D6A5",
    "brown": "#E9C779", "yellow": "#E9C779", "blue": "#76AEED",
    "magenta": "#C49AE8", "cyan": "#62D6C7", "white": "#D8E3F0",
    "brightblack": "#718096", "brightred": "#FF9FAA",
    "brightgreen": "#A0EAC0", "brightbrown": "#F6D992",
    "brightyellow": "#F6D992", "brightblue": "#9BC8FF",
    "brightmagenta": "#DCBBFF", "brightcyan": "#8BEFE1",
    "brightwhite": "#FFFFFF",
}

# Darker inks for ANSI text on a light canvas. Explicit colour pairs and
# indexed or truecolour values remain under the terminal application's control.
LIGHT_ANSI_TEXT = {
    "black": "#121D2B", "red": "#A52436", "green": "#106643",
    "brown": "#804D04", "yellow": "#804D04", "blue": "#2052AB",
    "magenta": "#843E99", "cyan": "#006273", "white": "#46546A",
    "brightblack": "#606C7D", "brightred": "#C4263F",
    "brightgreen": "#007644", "brightbrown": "#965F07",
    "brightyellow": "#965F07", "brightblue": "#165ED7",
    "brightmagenta": "#A52BB7", "brightcyan": "#007281",
    "brightwhite": "#5C677A",
}


_BLANK = pyte.screens.Char(" ")


class _Row(pyte.screens.StaticDefaultDict):
    """A screen row. It is part of the same line as the next row only if both say so.

    Either one can be moved, cleared or replaced later, even after the first has
    been saved to history.
    """

    wrapped = 0  # The column where its text ran on to the next row, or 0.
    continues = False  # Whether text ran on to it from the row before.
    retained = 0  # Previously visible columns hidden by a smaller view.


class _Cells(dict):
    """Each character as a cell in one style, made once and then shared."""

    def __init__(self, style):
        self.style = style

    def __missing__(self, char):
        if len(self) >= 4096:
            self.clear()
        cell = self[char] = self.style._replace(data=char)
        return cell


class DiskScreen(pyte.Screen):
    """Persist rows as they leave the normal screen, never an alternate screen."""

    _MAX_MARKS = 16
    _RUNS = re.compile("[ -~]+|[^ -~]")
    _STATE = (
        "buffer", "cursor", "margins", "savepoints", "tabstops", "mode",
        "charset", "g0_charset", "g1_charset", "columns", "lines", "saved_columns",
    )

    def __init__(self, columns: int, lines: int, append: Callable, reply: Callable):
        self._append = append
        self._reply = reply
        self.alternate = False
        self._normal_state = None
        self._styles = {}
        self._last_drawn = ""
        super().__init__(columns, lines)
        self.buffer = defaultdict(lambda: _Row(self.default_char))

    def cells(self, row: int) -> list[dict]:
        line = self.buffer[row]
        width = line.wrapped or max(self.columns, line.retained)
        cells = [line[column]._asdict() for column in range(width)]
        if line.wrapped:
            cells[-1]["wrap"] = True
        if line.continues:
            cells[0]["cont"] = True
        return cells

    def _save_row(self, row):
        line = self.buffer[row]
        # Columns that were never written take the row's default. pyte can write one past the end.
        width = line.wrapped or max(self.columns, line.retained)
        if line.default == _BLANK and not line.wrapped:
            width = min(max(line, default=-1) + 1, width)
        cells = [line[column] for column in range(width)]
        while cells and not line.wrapped and cells[-1] == _BLANK:
            cells.pop()
        self._append(cells, bool(line.wrapped), line.continues)

    def _save_visible_rows(self):
        used = [row for row, cells in self.buffer.items() if any(cell.data.strip() for cell in cells.values())]
        for row in range(max(used, default=-1) + 1):
            self._save_row(row)

    def index(self):
        top, bottom = self.margins or (0, self.lines - 1)
        # A program can reserve rows at the bottom. Text above them still scrolls away.
        if not self.alternate and top == 0 and self.cursor.y == bottom:
            self._save_row(top)
        super().index()

    def linefeed(self):
        line, below = self.buffer.get(self.cursor.y), self.buffer.get(self.cursor.y + 1, {})
        if line and line.wrapped and not any(cell.data.strip() for cell in below.values()):
            line.wrapped = 0  # The rest of the line has been cleared, so this ends it.
        super().linefeed()

    def cursor_down(self, count=None):
        super().cursor_down(count)
        # pyte also calls this without a count, when text wraps. Shells turn bracketed
        # paste on while a command is typed, and off before it runs.
        if count is not None and (2004 << 5) not in self.mode:
            above, row = self.buffer.get(self.cursor.y - 1), self.buffer.get(self.cursor.y, {})
            if above and above.wrapped and not any(cell.data.strip() for cell in row.values()):
                above.wrapped = 0  # zsh leaves a shortened command like this, then prints its output here.

    @staticmethod
    def _clear_split_character(line, column):
        """An edit at this cell boundary must not leave half a wide glyph behind."""
        right = line.get(column)
        if right is None or right.data or column <= 0:
            return
        left = line[column - 1]
        # An empty cell can also be padding before a wrap.
        if left.data and wcwidth(left.data[0]) == 2:
            line[column - 1] = left._replace(data=" ")
            line[column] = right._replace(data=" ")

    def _clip(self, line, columns):
        self._clear_split_character(line, columns)
        if line.wrapped > columns:
            line.wrapped = 0
        for column in list(line):
            if column >= columns:
                line.pop(column)
        line.retained = 0

    def _editing_row(self):
        """Once the device rewrites a row at the new width, discard its hidden tail."""
        line = self.buffer[self.cursor.y]
        if line.retained:
            self._clip(line, self.columns)
        return line

    def draw(self, data):
        """Draw text as pyte does, without stopping at a character that takes no space."""
        cursor = self.cursor
        cells = self._styles.get(cursor.attrs)
        if cells is None:
            if len(self._styles) >= 256:
                self._styles.clear()
            cells = self._styles[cursor.attrs] = _Cells(cursor.attrs)
        autowrap, insert = modes.DECAWM in self.mode, modes.IRM in self.mode
        for text in self._RUNS.findall(data):
            width = 1 if " " <= text[0] <= "~" else wcwidth(text)
            if width <= 0:
                # Accents, emoji selectors and the later parts of a Korean syllable.
                if unicodedata.category(text)[0] in "LM":
                    self._combine(text)
                continue
            self._last_drawn = text[-1]
            while text:
                if cursor.x + width > self.columns:
                    if autowrap:
                        self._wrap()
                    else:
                        cursor.x = max(0, self.columns - width)
                count = max(1, min(len(text), self.columns - cursor.x))
                if insert:
                    self.insert_characters(count * width)
                line, end = self._editing_row(), cursor.x + count * width
                self._clear_split_character(line, cursor.x)
                self._clear_split_character(line, end)
                if width == 1:
                    line.update(zip(range(cursor.x, end), map(cells.__getitem__, text[:count])))
                else:
                    line[cursor.x] = cells[text]
                    if cursor.x + 1 < self.columns:
                        line[cursor.x + 1] = cells[""]  # The second half of a wide character.
                if 0 < line.wrapped <= end:
                    line.wrapped = 0
                cursor.x, text = min(end, self.columns), text[count:]
        self.dirty.add(cursor.y)

    def _wrap(self):
        line = self.buffer[self.cursor.y]
        if self.cursor.x < self.columns:
            line = self._editing_row()
            self._clear_split_character(line, self.cursor.x)
            line[self.cursor.x] = self.cursor.attrs._replace(data="")  # A wide character did not fit.
        line.wrapped = max(self.columns, line.retained)
        self.carriage_return()
        self.index()
        self.buffer[self.cursor.y].continues = True

    def _combine(self, mark):
        """Add a character that takes no space to the one before it."""
        line, column = self.buffer[self.cursor.y], self.cursor.x - 1
        if column > 0 and not line[column].data:
            column -= 1
        if column >= 0 and len(line[column].data) < self._MAX_MARKS:
            line[column] = line[column]._replace(data=unicodedata.normalize("NFC", line[column].data + mark))

    def tab(self):
        if self.cursor.x < self.columns:  # A full row stays full, and the next character wraps.
            super().tab()

    def repeat_character(self, count=1):
        # Programs repeat within a row. More would let a few bytes fill the whole history.
        self.draw(self._last_drawn * min(count or 1, self.columns))

    def _origin(self):
        """The row that programs count from. pyte fails in origin mode if no scrolling region has been set."""
        return self.margins.top if self.margins and modes.DECOM in self.mode else 0

    def cursor_to_line(self, line=None):
        self.cursor.y = (line or 1) - 1 + self._origin()
        self.ensure_vbounds()

    def report_device_status(self, mode=0):
        if mode == 6:
            # pyte uses an extra column for pending wrap. The cursor is still on the last cell.
            column = min(self.cursor.x + 1, self.columns)
            self.write_process_input(f"\x1b[{self.cursor.y + 1 - self._origin()};{column}R")
        else:
            super().report_device_status(mode)

    def start_session(self):
        """Give a new connection a normal screen, on a clean line below what the last one left."""
        self._leave_alternate()
        if modes.DECSCNM in self.mode:
            super().reset_mode(modes.DECSCNM >> 5, private=True)
        rows = dict(self.buffer)
        super().reset()
        self._last_drawn = ""
        self.buffer.update(rows)
        self.savepoints.clear()
        used = [row for row, cells in rows.items() if any(cell.data.strip() for cell in cells.values())]
        if used:
            self.cursor.y = max(used)
            self.index()
            self._start_row()

    def reset(self):
        # Rows are saved again once a full reset has returned to the normal screen.
        self._leave_alternate()
        self._save_visible_rows()
        super().reset()
        self._last_drawn = ""

    def resize(self, lines=None, columns=None, *, view=False):
        new_lines, new_columns = lines or self.lines, columns or self.columns
        if (new_lines, new_columns) == (self.lines, self.columns):
            return 0
        # Consume unused rows below the cursor before moving visible content into
        # history. If rows must leave the top, move the cursor with their content.
        last_used = self.cursor.y
        for row, cells in self.buffer.items():
            if any(cell != self.default_char for cell in cells.values()):
                last_used = max(last_used, row)
        reduction = max(0, self.lines - new_lines)
        bottom_drop = min(reduction, max(0, self.lines - 1 - last_used))
        top_drop = reduction - bottom_drop
        if not self.alternate:
            for row in range(top_drop):
                self._save_row(row)
        self.buffer = defaultdict(self.buffer.default_factory, {
            row - top_drop: cells for row, cells in self.buffer.items()
            if top_drop <= row < self.lines - bottom_drop
        })
        if new_columns != self.columns:
            for cells in self.buffer.values():
                if new_columns < self.columns and (not view or self.alternate):
                    self._clip(cells, new_columns)
                else:
                    # A splitter drag must not erase completed text. Keep it on its
                    # original row for Find, copy and the eventual write to history.
                    width = max(cells.retained, cells.wrapped, min(max(cells, default=-1) + 1, self.columns))
                    cells.retained = width if width > new_columns else 0
        self.tabstops = {stop for stop in self.tabstops if stop < new_columns}
        self.tabstops.update(stop for stop in range(8, new_columns, 8) if stop >= self.columns)
        self.cursor.y = max(0, min(self.cursor.y - top_drop, new_lines - 1))
        if new_columns != self.columns:
            self.cursor.x = min(self.cursor.x, new_columns if view and not self.alternate else new_columns - 1)
        # A view that only gets narrower or wider keeps the same rows. Output still
        # arriving at the old width needs the scroll region that was set for them.
        if not view or new_lines != self.lines:
            self.set_margins()
        self.lines, self.columns = new_lines, new_columns
        self.dirty.update(range(self.lines))
        return top_drop

    def save_cursor(self):
        # DECSC has one saved cursor. A remote peer cannot grow a cursor stack.
        self.savepoints.clear()
        super().save_cursor()

    def restore_cursor(self):
        saved = deepcopy(self.savepoints[-1]) if self.savepoints else None
        super().restore_cursor()
        if saved is not None:
            self.savepoints[:] = [saved]

    def erase_in_display(self, how=0, *args, **kwargs):
        if how == 3:
            return  # This asks for the scrollback to be deleted, not the screen.
        # Keep completed normal-screen content available after a shell's clear.
        if how == 2 and not self.alternate:
            self._save_visible_rows()
        super().erase_in_display(how, *args, **kwargs)
        for row, cells in self.buffer.items():
            if how == 2 or (row > self.cursor.y if how == 0 else row < self.cursor.y):
                cells.wrapped, cells.continues, cells.retained = 0, False, 0
        if how == 0 and self.cursor.x == 0:
            self._start_row()

    def erase_in_line(self, how=0, private=False):
        line = self._editing_row()
        if how in (0, 1):
            self._clear_split_character(line, self.cursor.x + how)
        super().erase_in_line(how, private)
        self._erased_to(self.cursor.x + 1 if how == 1 else self.columns)
        if how == 2:
            self._start_row()

    def _clear_cut_edges(self, count):
        line = self._editing_row()
        self._clear_split_character(line, self.cursor.x)
        self._clear_split_character(line, self.cursor.x + (count or 1))

    def erase_characters(self, count=None):
        self._clear_cut_edges(count)
        super().erase_characters(count)
        self._erased_to(self.cursor.x + (count or 1))

    def delete_characters(self, count=None):
        self._clear_cut_edges(count)
        super().delete_characters(count)
        self._erased_to(self.columns)

    def insert_characters(self, count=None):
        line = self._editing_row()
        self._clear_split_character(line, self.cursor.x)
        if self.columns - (count or 1) > self.cursor.x:
            self._clear_split_character(line, self.columns - (count or 1))
        super().insert_characters(count)
        line.pop(self.columns, None)  # pyte keeps one character that was pushed off the end.
        if line.wrapped < self.columns:
            line.wrapped = 0

    def _erased_to(self, column):
        """Text cannot run on from a row that has lost its end."""
        line = self.buffer[self.cursor.y]
        if column >= line.wrapped:
            line.wrapped = 0

    def _start_row(self):
        """Separate this row from the one above.

        After output with no final newline, zsh and fish print spaces until they
        reach a new row, then clear it like this for the prompt. While a long
        command is being typed they only clear to the end of the row.
        """
        self.buffer[self.cursor.y].continues = False

    def _enter_alternate(self):
        if self.alternate:
            return
        self._normal_state = {key: deepcopy(getattr(self, key)) for key in self._STATE}
        self.alternate = True
        super().reset()

    def _leave_alternate(self):
        if not self.alternate or self._normal_state is None:
            return
        columns, lines = self.columns, self.lines
        for key, value in self._normal_state.items():
            setattr(self, key, value)
        self._normal_state = None
        self.alternate = False
        # These are original normal-screen rows, so preserve any removed rows.
        self.resize(columns=columns, lines=lines, view=True)
        self.dirty.update(range(self.lines))

    def set_mode(self, *modes, **kwargs):
        if kwargs.get("private"):
            for mode in modes:
                if mode in (47, 1047, 1049):
                    self._enter_alternate()
                elif mode == 1048:
                    self.save_cursor()
            modes = tuple(mode for mode in modes if mode not in (47, 1047, 1048, 1049))
        super().set_mode(*modes, **kwargs)

    def reset_mode(self, *modes, **kwargs):
        if kwargs.get("private"):
            for mode in modes:
                if mode in (47, 1047, 1049):
                    self._leave_alternate()
                elif mode == 1048:
                    self.restore_cursor()
            modes = tuple(mode for mode in modes if mode not in (47, 1047, 1048, 1049))
        super().reset_mode(*modes, **kwargs)

    def write_process_input(self, data):
        self._reply(data)

    def scroll_up(self, count=1):
        top, bottom = self.margins or (0, self.lines - 1)
        cursor_y = self.cursor.y
        self.cursor.y = bottom
        for _ in range(min(count or 1, bottom - top + 1)):
            self.index()
        self.cursor.y = cursor_y

    def scroll_down(self, count=1):
        top, bottom = self.margins or (0, self.lines - 1)
        cursor_y = self.cursor.y
        self.cursor.y = top
        for _ in range(min(count or 1, bottom - top + 1)):
            self.reverse_index()
        self.cursor.y = cursor_y

    @property
    def application_cursor(self):
        return (1 << 5) in self.mode

    @property
    def bracketed_paste(self):
        return (2004 << 5) in self.mode


class TerminalStream(pyte.Stream):
    _STYLES = re.compile(r"(?:\x1b\[[0-9;]*m)*")
    csi = dict(pyte.Stream.csi, S="scroll_up", T="scroll_down", b="repeat_character")
    events = pyte.Stream.events | {"scroll_up", "scroll_down", "repeat_character"}
    _CSI = re.compile(r"(?:\x1b\[|\x9b)(\??)([0-9;]*)([@-~])")
    _CONTROL = re.compile("[\x1b\x9b\x9d]")
    # pyte would print part of a longer escape sequence, or lose its place in the output.
    _ESCAPE = re.compile("\x1b(?:[^ -/]|[#%()].)", re.DOTALL)
    # It reads the rest of any other string as new output, or waits for a second end.
    _TITLE = re.compile("(?:\x1b]|\x9d)[012];")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restart()

    def restart(self):
        """Forget a control sequence that was cut off when a connection ended."""
        self._control_state = "text"
        self._control_buffer = ""
        self._control_discard = False
        self._initialize_parser()

    @classmethod
    def _supported_csi(cls, sequence):
        """Reduce a complete CSI sequence to one that pyte can execute safely.

        pyte ignores most prefixes, then calls the handler for the final letter
        with every parameter. Queries such as Vim's CSI ? 4 m would raise there,
        and CSI > 4 ; 2 m would turn on underlining.
        """
        # Control characters inside a sequence take effect before it does.
        controls = "".join(char for char in sequence[1:] if char < " ")
        match = cls._CSI.fullmatch("".join(char for char in sequence if char >= " " or char == "\x1b"))
        if match is None:
            return controls
        private, text, command = match.groups()
        if private and command not in "hlJK":
            return controls
        params = text.split(";")
        if command == "T" and len(params) > 1:
            return controls  # xterm mouse tracking, not a scroll.
        if command in "JK" and int(params[0] or 0) > (3 if command == "J" else 2):
            return controls
        if command not in "hlm":
            params = params[:2 if command in "Hfr" else 1]
        return f"{controls}\x1b[{private}{';'.join(params)}{command}"

    def feed(self, data):
        """Bound incomplete remote control strings across arbitrary read chunks.

        Oversized OSC payloads are discarded through their terminator. Raw output
        is still retained by the recording layer. CSI parameters are bounded
        before pyte converts them to integers or stores its parameter list.
        """
        output, position = [], 0
        while position < len(data):
            state = self._control_state
            if state == "text":
                start = self._CONTROL.search(data, position)
                if start is None:
                    output.append(data[position:])
                    break
                output.append(data[position:start.start()])
                position, char = start.end(), start.group()
                self._control_state = {"\x1b": "escape", "\x9b": "csi", "\x9d": "osc"}[char]
                self._control_buffer = char
                self._control_discard = False
                continue
            char = data[position]
            position += 1
            if state == "escape":
                if char == "\x1b":
                    self._control_buffer = ""  # The last sequence was cut short.
                self._control_buffer += char
                if self._control_buffer in ("\x1b]", "\x1b["):
                    self._control_state = "osc" if char == "]" else "csi"
                elif char != "\x1b" and (not " " <= char <= "/" or len(self._control_buffer) > 8):
                    if self._ESCAPE.fullmatch(self._control_buffer):
                        output.append(self._control_buffer)
                    self._control_state, self._control_buffer = "text", ""
                continue
            if not self._control_discard:
                self._control_buffer += char
                limit = 8192 if state in ("osc", "osc_escape") else 1024
                if len(self._control_buffer) > limit:
                    self._control_buffer = ""
                    self._control_discard = True
            complete = False
            if state in ("osc", "osc_escape"):
                complete = char in ("\x07", "\x9c") or (state == "osc_escape" and char == "\\")
                self._control_state = "osc_escape" if char == "\x1b" else "osc"
            else:
                complete = "@" <= char <= "~"
                if char == "\x1b":
                    self._control_state, self._control_buffer = "escape", char
                    self._control_discard = False
                    continue
                if char in ("\x18", "\x1a") or ord(char) > 126:
                    complete, self._control_discard = True, True
            if complete:
                if not self._control_discard:
                    if state == "csi":
                        output.append(self._supported_csi(self._control_buffer))
                    elif self._TITLE.match(self._control_buffer):
                        output.append(self._control_buffer)
                self._control_state, self._control_buffer = "text", ""
                self._control_discard = False
        parsed = "".join(output)
        # Test complete parsed controls, even when an SGR spans reads.
        self.style_only = self._STYLES.fullmatch(parsed) is not None
        if parsed:
            super().feed(parsed)


def _windows_altgr_text(event: QKeyEvent) -> str:
    """Keep text translated by an AltGr layout instead of treating it as Ctrl."""
    if sys.platform != "win32":
        return ""
    modifiers, text = event.modifiers(), event.text()
    altgr = bool(modifiers & Qt.KeyboardModifier.GroupSwitchModifier) or bool(
        modifiers & Qt.KeyboardModifier.ControlModifier
        and modifiers & Qt.KeyboardModifier.AltModifier
    )
    return text if altgr and text.isprintable() else ""


def key_sequence(event: QKeyEvent, application_cursor=False) -> str:
    """Translate Qt keys into terminal input, including physical Ctrl on macOS."""
    key, modifiers = event.key(), event.modifiers()
    control = Qt.KeyboardModifier.MetaModifier if sys.platform == "darwin" else Qt.KeyboardModifier.ControlModifier
    alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
    shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    ctrl = bool(modifiers & control)
    modifier_number = 1 + int(shift) + 2 * int(alt) + 4 * int(ctrl)
    arrows = {Qt.Key.Key_Up: "A", Qt.Key.Key_Down: "B", Qt.Key.Key_Right: "C", Qt.Key.Key_Left: "D", Qt.Key.Key_Home: "H", Qt.Key.Key_End: "F"}
    if key in arrows:
        if modifier_number > 1:
            return f"\x1b[1;{modifier_number}{arrows[key]}"
        return "\x1b" + ("O" if application_cursor else "[") + arrows[key]
    tilde = {Qt.Key.Key_Insert: 2, Qt.Key.Key_Delete: 3, Qt.Key.Key_PageUp: 5, Qt.Key.Key_PageDown: 6, Qt.Key.Key_F5: 15, Qt.Key.Key_F6: 17, Qt.Key.Key_F7: 18, Qt.Key.Key_F8: 19, Qt.Key.Key_F9: 20, Qt.Key.Key_F10: 21, Qt.Key.Key_F11: 23, Qt.Key.Key_F12: 24}
    if key in tilde:
        suffix = f";{modifier_number}" if modifier_number > 1 else ""
        return f"\x1b[{tilde[key]}{suffix}~"
    if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F4:
        suffix = chr(ord("P") + key - Qt.Key.Key_F1)
        return f"\x1b[1;{modifier_number}{suffix}" if modifier_number > 1 else "\x1bO" + suffix
    if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        return "\r"
    if key == Qt.Key.Key_Backspace:
        return "\x1b\x7f" if alt else "\x7f"
    if key == Qt.Key.Key_Escape:
        return "\x1b"
    if key == Qt.Key.Key_Backtab or (key == Qt.Key.Key_Tab and shift):
        return "\x1b[Z"
    if key == Qt.Key.Key_Tab:
        return "\t"
    altgr_text = _windows_altgr_text(event)
    if altgr_text:
        return altgr_text
    if ctrl:
        if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            return chr(key - Qt.Key.Key_A + 1)
        control_keys = {Qt.Key.Key_Space: "\0", Qt.Key.Key_At: "\0", Qt.Key.Key_BracketLeft: "\x1b", Qt.Key.Key_Backslash: "\x1c", Qt.Key.Key_BracketRight: "\x1d", Qt.Key.Key_AsciiCircum: "\x1e", Qt.Key.Key_Underscore: "\x1f"}
        return control_keys.get(key, "")
    text = event.text()
    # Option types layout characters on macOS, such as # on a UK keyboard.
    meta = alt and sys.platform != "darwin"
    return ("\x1b" if meta else "") + text if text else ""


class TerminalWidget(QAbstractScrollArea):
    _SLICE = 1024
    input_ready = Signal(str)
    resized = Signal(int, int)
    failed = Signal(str)
    find_requested = Signal()
    find_status = Signal(str)

    def __init__(self, store, session_id: str, parent=None, *, automatic_replies=True):
        super().__init__(parent)
        self.store, self.session_id = store, session_id
        self._history_count = store.line_count(session_id)
        self._connected = False
        self._connection_epoch = 0
        self.confirm_paste = lambda _text: True
        self._selection_start = self._selection_end = None
        self._unclipped_cursor = None
        self._top_line = 0
        self._logical_maximum = 0
        self._wheel_rows = 0.0
        self._last_error = None
        self._new_rows = []
        self._find_query = ""
        self._find_match = None
        self._find_state = None
        self._find_timer = QTimer(self)
        self._find_timer.setInterval(0)
        self._find_timer.timeout.connect(self._find_batch)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(12)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(font)
        self._measure_cells()
        self._padding = 8
        reply = self.input_ready.emit if automatic_replies else lambda _: None
        self.screen = DiskScreen(80, 24, self._append_line, reply)
        self.stream = TerminalStream(self.screen)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        self.verticalScrollBar().valueChanged.connect(self._scroll_changed)
        self.setObjectName("terminal")
        self._update_range(True)

    def _measure_cells(self):
        metrics = QFontMetrics(self.font(), self.viewport())
        self._cell_width = max(1, metrics.horizontalAdvance("M"))
        self._cell_height = max(1, metrics.height() + 2)
        self._ascent = metrics.ascent() + 1

    def event(self, event):
        handled = super().event(event)
        if hasattr(self, "screen") and event.type() in (
            QEvent.Type.DevicePixelRatioChange, QEvent.Type.ScreenChangeInternal,
            QEvent.Type.FontChange, QEvent.Type.Show,
        ):
            self._measure_cells()
            self._fit_screen()
            self.viewport().update()
        return handled

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self.viewport().update()

    def sizeHint(self):
        return QSize(80 * self._cell_width + self._padding * 2 + 10, 24 * self._cell_height + self._padding * 2)

    def _append_line(self, *row):
        self._new_rows.append(row)
        self._history_count += 1

    @contextmanager
    def _changing_screen(self):
        """Save every row that a change moves into history together, once it is done."""
        try:
            yield
            if self._new_rows:
                self.store.append_lines(self.session_id, self._new_rows)
        except Exception as error:
            try:
                self._history_count = self.store.line_count(self.session_id)
            except Exception:
                pass
            self._error(error)
        finally:
            self._new_rows = []

    def _error(self, error):
        message = f"Terminal history could not be read or saved: {error}"
        if message != self._last_error:
            self._last_error = message
            self.failed.emit(message)

    def feed(self, text: str, seconds=None, *, columns=None) -> str:
        """Draw received text. With a time limit, return the part there was no time for."""
        deadline = None if seconds is None else time.monotonic() + seconds

        def draw_block():
            nonlocal text
            while text:
                part, text = text[:self._SLICE], text[self._SLICE:]
                self.stream.feed(part)
                if not self.stream.style_only:
                    self._unclipped_cursor = None
                if deadline is not None and time.monotonic() >= deadline:
                    return

        def draw():
            # The device may already have erased or wrapped a row at the
            # previous width. Replay at that width without resizing the link.
            current = self.screen.columns
            if columns is None or columns == current:
                draw_block()
                return
            self._resize_view(columns, self.screen.lines)
            try:
                draw_block()
            finally:
                self._resize_view(current, self.screen.lines)

        self._change(draw)
        return text

    def start_session(self):
        """Separate a new connection from whatever the previous one left on screen."""
        self.stream.restart()
        self._unclipped_cursor = None
        self._change(self.screen.start_session)

    def _change(self, draw):
        follow = self._top_line >= self._logical_maximum
        old_alternate = self.screen.alternate
        with self._changing_screen():
            draw()
        if old_alternate != self.screen.alternate:
            self._selection_start = self._selection_end = None
            self.cancel_find()
            self._find_match = None
            self.find_status.emit("")
            follow = True
        self._update_range(follow)
        self.viewport().update()

    @property
    def connected(self):
        return self._connected

    def set_connected(self, connected: bool):
        self._connection_epoch += 1
        self._connected = connected
        if connected:
            self._last_error = None  # The same failure must stop this connection too.
        self.viewport().update()

    @property
    def history_count(self):
        return self._history_count

    def _visible_rows(self):
        return max(1, (self.viewport().height() - self._padding * 2) // self._cell_height)

    def _visible_columns(self):
        return max(2, (self.viewport().width() - self._padding * 2) // self._cell_width)

    def _total_rows(self):
        return self.screen.lines + (0 if self.screen.alternate else self._history_count)

    def _update_range(self, follow=False):
        self._logical_maximum = max(0, self._total_rows() - self._visible_rows())
        bar = self.verticalScrollBar()
        bar.blockSignals(True)
        bar.setRange(0, min(self._logical_maximum, 2_147_483_647))
        bar.setPageStep(self._visible_rows())
        bar.blockSignals(False)
        self.scroll_to_line(self._logical_maximum if follow else self._top_line)

    def scroll_to_line(self, row):
        """Python row indices have no history cap, including beyond Qt's int range."""
        self._top_line = max(0, min(int(row), self._logical_maximum))
        bar = self.verticalScrollBar()
        position = round(self._top_line * bar.maximum() / self._logical_maximum) if self._logical_maximum else 0
        bar.blockSignals(True)
        bar.setValue(position)
        bar.blockSignals(False)
        self.viewport().update()

    def _scroll_changed(self, value):
        maximum = self.verticalScrollBar().maximum()
        self._top_line = round(value * self._logical_maximum / maximum) if maximum else 0
        self.viewport().update()

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()

    def _rows(self, start, count):
        history = 0 if self.screen.alternate else self._history_count
        result = []
        if start < history:
            result.extend(self.store.read_lines(self.session_id, start, min(count, history - start)))
        live_start = max(0, start - history)
        live_count = count - len(result)
        for row in range(live_start, min(self.screen.lines, live_start + live_count)):
            result.append(self.screen.cells(row))
        return result

    @staticmethod
    def _colour(value, default, named=ANSI_COLOURS):
        if value in (None, "default"):
            return default
        value = named.get(value, value)
        if len(value) == 6 and not value.startswith("#"):
            value = "#" + value
        colour = QColor(value)
        return colour if colour.isValid() else default

    def _selection(self):
        if self._selection_start is None or self._selection_end is None:
            return None
        return tuple(sorted((self._selection_start, self._selection_end)))

    def paintEvent(self, event):
        theme = current_theme()
        background = QColor(theme.console)
        foreground = QColor(theme.text)
        highlight = QColor(theme.selection)
        inks = LIGHT_ANSI_TEXT if theme.light else ANSI_COLOURS
        dark_ink, light_ink = QColor(Qt.black), QColor(Qt.white)
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), background)
        try:
            rows = self._rows(self._top_line, self._visible_rows() + 1)
        except Exception as error:
            painter.end()
            self._error(error)
            return
        selection = self._selection()
        columns = self._visible_columns()
        fonts, pen = {}, None
        for row_offset, cells in enumerate(rows):
            y = self._padding + row_offset * self._cell_height
            logical_row = self._top_line + row_offset
            if len(cells) > columns:
                # Keep hidden columns, and half of a wide character, out of the margin.
                last, hidden = cells[columns - 1], cells[columns]
                cells = cells[:columns]
                if hidden.get("data") == "" and last.get("data") and wcwidth(last["data"][0]) == 2:
                    cells[-1] = dict(last, data=" ")
            for column, cell in enumerate(cells):
                data = cell.get("data", " ")
                if data == "":
                    # pyte reserves the second cell of a full-width character.
                    continue
                x = self._padding + column * self._cell_width
                if cell.get("bg") in (None, "default"):
                    bg = background
                    fg = self._colour(cell.get("fg"), foreground, inks)
                else:
                    # A command may request a black background even in Daylight.
                    # Only adjust the ink when the application left it unspecified.
                    bg = self._colour(cell["bg"], background)
                    fallback = light_ink if qGray(bg.rgb()) < 120 else dark_ink
                    fg = self._colour(cell.get("fg"), fallback)
                if cell.get("reverse"):
                    fg, bg = bg, fg
                if selection and selection[0] <= (logical_row, column) < selection[1]:
                    bg, fg = highlight, foreground
                if bg != background:
                    width = 2 if column + 1 < len(cells) and cells[column + 1].get("data") == "" else 1
                    painter.fillRect(QRect(x, y, self._cell_width * width, self._cell_height), bg)
                style = tuple(bool(cell.get(name)) for name in ("bold", "italics", "underscore", "strikethrough"))
                if data == " " and not any(style[2:]):
                    continue
                if style not in fonts:
                    font = fonts[style] = QFont(self.font())
                    font.setBold(style[0])
                    font.setItalic(style[1])
                    font.setUnderline(style[2])
                    font.setStrikeOut(style[3])
                if pen != (style, fg):
                    pen = style, fg
                    painter.setFont(fonts[style])
                    painter.setPen(fg)
                painter.drawText(x, y + self._ascent, data)
        cursor = self.screen.cursor
        cursor_row = cursor.y + (0 if self.screen.alternate else self._history_count) - self._top_line
        if self._connected and not cursor.hidden and 0 <= cursor_row < self._visible_rows():
            x = self._padding + min(cursor.x, self.screen.columns - 1) * self._cell_width
            y = self._padding + cursor_row * self._cell_height
            painter.setPen(QColor(theme.accent))
            painter.drawRect(x, y, self._cell_width - 1, self._cell_height - 1)
        painter.end()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "screen"):
            self._fit_screen()

    def _fit_screen(self):
        # Reparenting can briefly leave a hidden terminal with an empty viewport.
        if (not self.isVisible() or self.viewport().width() < self._padding * 2 + 2 * self._cell_width
                or self.viewport().height() < self._padding * 2 + self._cell_height):
            return
        columns, lines = self._visible_columns(), self._visible_rows()
        if (columns, lines) != (self.screen.columns, self.screen.lines):
            follow = self._top_line >= self._logical_maximum
            with self._changing_screen():
                self._resize_view(columns, lines)
            self._update_range(follow)
            self.resized.emit(columns, lines)

    def _resize_view(self, columns, lines):
        if not self.screen.alternate:
            # Normal rows retain their absolute indices when saved to history.
            x = self._unclipped_cursor if self._unclipped_cursor is not None else self.screen.cursor.x
            self.screen.resize(columns=columns, lines=lines, view=True)
            self.screen.cursor.x = min(x, columns)
            self._unclipped_cursor = x if x > columns else None
            return

        # Alternate rows are discarded, so move both ends with the text.
        self._unclipped_cursor = None
        old_columns = self.screen.columns
        dropped = self.screen.resize(columns=columns, lines=lines, view=True)

        def remap(points):
            if not points or any(not 0 <= row - dropped < lines or col > columns for row, col in points):
                return None
            if columns < old_columns and points[0][0] != points[1][0]:
                return None
            return tuple((row - dropped, col) for row, col in points)

        if self._selection():
            selection = remap((self._selection_start, self._selection_end))
            self._selection_start, self._selection_end = selection or (None, None)
        if self._find_match:
            self._find_match = remap(self._find_match)
            if not self._find_match:
                self.find_status.emit("")
        if self._find_state:
            self.find_text(self._find_query, self._find_state["backwards"])

    def focusNextPrevChild(self, next):
        return False

    def accepts_input(self):
        """Only the visible terminal with keyboard focus may handle user input."""
        window = self.window()
        return (self.isVisible() and self.isEnabled() and not window.isMinimized()
                and QApplication.activeWindow() is window and QApplication.focusWidget() is self
                and QApplication.activeModalWidget() is None and QApplication.activePopupWidget() is None)

    def keyPressEvent(self, event):
        event.accept()
        if not self.accepts_input():
            return
        modifiers, key = event.modifiers(), event.key()
        ctrl_shift = bool(modifiers & Qt.KeyboardModifier.ControlModifier and modifiers & Qt.KeyboardModifier.ShiftModifier) and not _windows_altgr_text(event)
        # Qt uses ControlModifier for the platform command key, including Cmd
        # on macOS. Physical macOS Ctrl remains available to the remote shell.
        if modifiers == Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_A:
            self.select_all()
        elif modifiers == Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_F:
            self.find_requested.emit()
        elif (sys.platform == "darwin" and event.matches(QKeySequence.StandardKey.Copy)) or (ctrl_shift and key == Qt.Key.Key_C):
            self.copy_selection()
        elif (sys.platform == "darwin" and event.matches(QKeySequence.StandardKey.Paste)) or (ctrl_shift and key == Qt.Key.Key_V) or (key == Qt.Key.Key_Insert and modifiers & Qt.KeyboardModifier.ShiftModifier):
            self.paste()
        elif modifiers == Qt.KeyboardModifier.ShiftModifier and key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            direction = -1 if key == Qt.Key.Key_PageUp else 1
            self.scroll_to_line(self._top_line + direction * self._visible_rows())
        elif self._connected:
            sequence = key_sequence(event, self.screen.application_cursor)
            if sequence:
                self._selection_start = self._selection_end = None
                self.scroll_to_line(self._logical_maximum)
                self.input_ready.emit(sequence)

    def inputMethodEvent(self, event):
        if self._connected and self.accepts_input() and event.commitString():
            self._selection_start = self._selection_end = None
            self.scroll_to_line(self._logical_maximum)
            self.input_ready.emit(event.commitString())
        event.accept()

    def paste(self):
        if not self._connected or not self.accepts_input():
            return
        epoch = self._connection_epoch
        text = QApplication.clipboard().text().replace("\r\n", "\n").replace("\r", "\n")
        # A platform clipboard request can process events while waiting for its owner.
        if not text or epoch != self._connection_epoch or not self._connected or not self.accepts_input():
            return
        # Clipboard text must not be able to end the paste, press Ctrl+C or run as input.
        text = re.sub("[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)
        if "\n" in text.strip() and not self.screen.bracketed_paste:
            if not self.confirm_paste(text) or epoch != self._connection_epoch or not self._connected:
                return
        text = "\x1b[200~" + text + "\x1b[201~" if self.screen.bracketed_paste else text.replace("\n", "\r")
        self.scroll_to_line(self._logical_maximum)
        self.input_ready.emit(text)

    def selected_text(self):
        selection = self._selection()
        if not selection or selection[0] == selection[1]:
            return ""
        (first_row, first_col), (last_row, last_col) = selection
        output, runs_on = [], False
        # Only an explicit copy materialises the requested text for the clipboard.
        for start in range(first_row, last_row + 1, 256):
            for offset, row in enumerate(self._rows(start, min(256, last_row + 1 - start))):
                number = start + offset
                left = first_col if number == first_row else 0
                right = last_col if number == last_row else len(row)
                if output and not (runs_on and row and row[0].get("cont")):
                    output[-1] = output[-1].rstrip() + "\n"
                output.append("".join(cell.get("data", " ") for cell in row[left:right]))
                runs_on = row and row[-1].get("wrap")
        return "".join(output[:-1]) + output[-1].rstrip() if output else ""

    def select_all(self):
        """Select the complete current buffer, including disk-backed history."""
        self.cancel_find()
        self._find_match = None
        history = 0 if self.screen.alternate else self._history_count
        last_row, last_col = max(0, history - 1), None
        for row in range(self.screen.lines - 1, -1, -1):
            cells = self.screen.cells(row)
            used = [column for column, cell in enumerate(cells) if cell.get("data", " ").strip()]
            if used:
                last_row = history + row
                last_col = used[-1] + 1
                if last_col < len(cells) and cells[last_col].get("data") == "":
                    last_col += 1
                break
        if last_col is None:
            try:
                rows = self._rows(last_row, 1)
                last_col = len(rows[0]) if rows else 0
            except Exception as error:
                self._error(error)
                return
        self._selection_start, self._selection_end = (0, 0), (last_row, last_col)
        self.viewport().update()

    @staticmethod
    def _searchable_row(cells):
        """Map Unicode text offsets back to terminal cells for highlighting."""
        text, starts, ends = [], [], []
        for column, cell in enumerate(cells):
            data = cell.get("data", " ")
            end = column + 1
            if end < len(cells) and cells[end].get("data") == "":
                end += 1
            text.append(data)
            starts.extend([column] * len(data))
            ends.extend([end] * len(data))
        return "".join(text), starts, ends

    def cancel_find(self):
        self._find_timer.stop()
        self._find_state = None

    def find_text(self, query, backwards=False):
        """Find literal text across history and the live screen in small batches."""
        self.cancel_find()
        if not query:
            self._find_query, self._find_match = "", None
            self.find_status.emit("")
            return
        total = self._total_rows()
        previous = self._find_match if query == self._find_query else None
        if query != self._find_query:
            self._find_match = None
        self._find_query = query
        if previous:
            anchor = previous[0] if backwards else previous[1]
            anchor = (min(anchor[0], total - 1), anchor[1])
        else:
            anchor = (total - 1, float("inf")) if backwards else (0, 0)
        # The second pass wraps, including the old match when it is the only one.
        ranges = [(anchor[0], -1, -1), (total - 1, anchor[0] - 1, -1)] if backwards else [(anchor[0], total, 1), (0, anchor[0] + 1, 1)]
        self._find_state = dict(pattern=re.compile(re.escape(query), re.IGNORECASE),
                                backwards=backwards, anchor=anchor, ranges=ranges,
                                phase=0, row=ranges[0][0], alternate=self.screen.alternate)
        self.find_status.emit("Searching…")
        self._find_timer.start()

    def _find_batch(self):
        state = self._find_state
        if state is None:
            return
        if state["alternate"] != self.screen.alternate:
            self.cancel_find()
            return
        _, stop, step = state["ranges"][state["phase"]]
        count = min(256, abs(stop - state["row"]))
        if not count:
            if state["phase"] == 0:
                state["phase"] = 1
                state["row"] = state["ranges"][1][0]
            else:
                self.cancel_find()
                self._find_match = None
                self.find_status.emit("No matches")
            return
        start = state["row"] if step == 1 else state["row"] - count + 1
        try:
            rows = self._rows(start, count)
            numbered = list(enumerate(rows, start))
            for number, cells in numbered[::step]:
                text, starts, ends = self._searchable_row(cells)
                matches = state["pattern"].finditer(text)
                found = None
                for match in matches:
                    first, last = (number, starts[match.start()]), (number, ends[match.end() - 1])
                    before = last <= state["anchor"]
                    after = first >= state["anchor"]
                    eligible = (before if state["backwards"] else after) if state["phase"] == 0 else (not before if state["backwards"] else not after)
                    if eligible:
                        found = (first, last)
                        if not state["backwards"]:
                            break
                if found:
                    wrapped = state["phase"] == 1
                    self.cancel_find()
                    self._find_match = found
                    self._selection_start, self._selection_end = found
                    self.scroll_to_line(max(0, number - self._visible_rows() // 2))
                    self.find_status.emit("Match (wrapped)" if wrapped else "Match")
                    return
        except Exception as error:
            self.cancel_find()
            self.find_status.emit("Search failed")
            self._error(error)
            return
        state["row"] += step * count

    def copy_selection(self):
        try:
            text = self.selected_text()
        except Exception as error:
            self._error(error)
            return
        if text:
            QApplication.clipboard().setText(text)

    def _point_cell(self, point):
        column = max(0, min(self.screen.columns, (point.x() - self._padding) // self._cell_width))
        row = self._top_line + max(0, (point.y() - self._padding) // self._cell_height)
        return min(self._total_rows() - 1, row), column

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            self._selection_start = self._selection_end = self._point_cell(event.position().toPoint())
            self.viewport().update()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton and self._selection_start is not None:
            point = event.position().toPoint()
            if point.y() < 0:
                self.scroll_to_line(self._top_line - 1)
            elif point.y() > self.viewport().height():
                self.scroll_to_line(self._top_line + 1)
            self._selection_end = self._point_cell(point)
            self.viewport().update()
            event.accept()

    def mouseDoubleClickEvent(self, event):
        row, column = self._point_cell(event.position().toPoint())
        try:
            rows = self._rows(row, 1)
            # One entry for each column, as a wide character has an empty second cell.
            text = [cell.get("data", " ") for cell in rows[0]] if rows else []
            start, end = min(column, len(text)), min(column, len(text))
            while start > 0 and not text[start - 1].isspace():
                start -= 1
            while end < len(text) and not text[end].isspace():
                end += 1
            self._selection_start, self._selection_end = (row, start), (row, end)
            self.viewport().update()
        except Exception as error:
            self._error(error)

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if not steps and event.pixelDelta().y():
            steps = event.pixelDelta().y() / self._cell_height
        # Trackpads send many small steps. Carry the fraction of a row forward.
        rows = self._wheel_rows + steps * 3
        self._wheel_rows = rows - int(rows)
        self.scroll_to_line(self._top_line - int(rows))
        event.accept()

    def contextMenuEvent(self, event):
        epoch = self._connection_epoch
        menu = QMenu(self)
        copy = menu.addAction("Copy selection", self.copy_selection)
        copy.setEnabled(bool(self._selection() and self._selection_start != self._selection_end))
        paste = menu.addAction("Paste")
        paste.setEnabled(self._connected and self.accepts_input())
        menu.addSeparator()
        menu.addAction("Select all", self.select_all)
        menu.addAction("Find…", self.find_requested.emit)
        menu.addSeparator()
        menu.addAction("Jump to live output", lambda: self.scroll_to_line(self._logical_maximum))
        # A popup temporarily owns keyboard focus. Recheck the original target after dismissal.
        if menu.exec(event.globalPos()) is paste and epoch == self._connection_epoch:
            self.paste()
        menu.deleteLater()
