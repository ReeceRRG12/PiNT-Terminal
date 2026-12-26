"""Recorded CLI output must interpret editing bytes instead of displaying boxes."""

import re

import pytest
from wcwidth import wcwidth

from pint_terminal import transcript as transcript_module
from pint_terminal.transcript import TranscriptRenderer


def render(text, columns=None):
    transcript = TranscriptRenderer()
    transcript.feed(text, columns)
    return transcript.drain() + transcript.current_line


def test_switch_command_correction_and_pager_erasure():
    prompt = "--More--, next page: Space, next line: Return key, quit: Control-c"
    raw = ("switch#show int eth 1.1/0\b \b\b \b/1/1\r\n"
           "GigabitEthernet1/1/1 is up\r\n" + prompt + "\b \b" * len(prompt)
           + "20 input errors, 0 CRC\r\n")
    assert render(raw) == ("switch#show int eth 1.1/1/1\n"
                           "GigabitEthernet1/1/1 is up\n"
                           "20 input errors, 0 CRC\n")


def test_full_reset_discards_the_previous_character_for_repeat():
    assert render("first!\x1bc\x1b[3bnew-\x1b[2b") == "new---"


def test_backspace_moves_cursor_without_deleting_until_overwritten():
    assert render("abc\b") == "abc"
    assert render("abc\bX\n") == "abX\n"
    assert render("abc\b \b\n") == "ab\n"


def test_carriage_return_overwrite_erase_and_tabs():
    assert render("progress 10%\rprogress 100%\r\n") == "progress 100%\n"
    assert render("long status\rOK\x1b[K\r\n") == "OK\n"
    assert render("old\x1b[2Knew\r\n") == "   new\n"
    assert render("a\tb\r\n") == "a       b\n"
    assert render("abcdef\x1b[3DXY\x1b[K\n") == "abcXY\n"
    assert render("abcdef\x1b[2G\x1b[2P\n") == "adef\n"


def test_ansi_strings_and_editing_work_at_every_chunk_split():
    raw = ("\x1b]0;private title\x07\x1b[32mport 1/2\x1b[0m"
           "\x1b[1D1\r\n\x1bPdiscarded payload\x1b\\next\x9dtitle\x9c!")
    expected = "port 1/1\nnext!"
    for split in range(len(raw) + 1):
        transcript = TranscriptRenderer()
        transcript.feed(raw[:split])
        prefix = transcript.drain()
        transcript.feed(raw[split:])
        assert prefix + transcript.drain() + transcript.current_line == expected
    transcript = TranscriptRenderer()
    output = ""
    for char in raw:
        transcript.feed(char)
        output += transcript.drain()
    assert output + transcript.current_line == expected


def test_page_boundary_keeps_partial_line_and_control_state():
    transcript = TranscriptRenderer()
    transcript.feed("complete\r\ncommand 12\x1b[")
    assert transcript.drain() == "complete\n"
    assert transcript.current_line == "command 12"
    transcript.feed("D3\r")
    assert transcript.drain() == ""
    assert transcript.current_line == "command 13"
    transcript.feed("\nnext")
    assert transcript.drain() == "command 13\n"
    assert transcript.current_line == "next"


def test_nonprinting_controls_do_not_become_missing_glyph_boxes():
    raw = "a\x00\x07\x7fb\x01\x02\x0e\x0f\x11\x13\x18\x1a\x80\x85\x9cc\r\x00\n"
    assert render(raw) == "abc\n"
    assert render("\x9b31mgreen\x9b0m\n") == "green\n"
    assert render("\x1b(0ascii\x1b(B\n") == "ascii\n"


def test_unicode_and_wide_display_columns_survive_editing():
    assert render("café cafe\u0301 日本語🙂\r\n") == "café cafe\u0301 日本語🙂\n"
    assert render("界X\bY\r\n") == "界Y\n"
    assert render("界\b\bA\x1b[K\n") == "A\n"
    assert render("A界B\x1b[2Gx\n") == "Ax B\n"
    assert render("a\u0301\bX\n") == "X\n"


def test_malformed_sequences_and_cursor_requests_are_bounded():
    transcript = TranscriptRenderer()
    transcript.feed("\x1b[" + "9" * 100000)
    assert len(transcript._control) <= transcript.MAX_CONTROL
    transcript.feed("Gsafe\n")
    assert transcript.drain() == "safe\n"
    transcript.feed("\x1b[" + "9" * 900 + "Gend")
    assert len(transcript._cells) <= transcript.MAX_COLUMNS
    transcript.feed("\r\x1b[2K" + "x" * 100000)
    assert len(transcript._cells) == transcript.MAX_COLUMNS
    transcript.feed("\u0301" * 100000)
    assert all(cell is None or len(cell) <= transcript.MAX_CELL_CODEPOINTS for cell in transcript._cells)
    transcript.feed("\x1b]" + "x" * 100000 + "\x1b[31m\x1b\\\rOK\x1b[K\n")
    assert transcript.drain() == "OK\n"


def test_overlong_printable_lines_are_visibly_marked_and_next_line_is_clean():
    transcript = TranscriptRenderer()
    visible = "x" * transcript.MAX_COLUMNS
    transcript.feed(visible)
    assert transcript.current_line == visible
    transcript.feed("omitted output")
    assert transcript.current_line == visible + transcript.TRUNCATION_MARKER
    assert len(transcript._cells) == transcript.MAX_COLUMNS
    transcript.feed("\r\nnext line\n")
    assert transcript.drain() == visible + transcript.TRUNCATION_MARKER + "\nnext line\n"
    assert transcript.current_line == ""


def test_combining_overflow_is_marked_and_line_clear_or_reset_removes_marker():
    transcript = TranscriptRenderer()
    source = "a" + "\u0301" * transcript.MAX_CELL_CODEPOINTS
    transcript.feed(source)
    assert transcript.current_line == source[:transcript.MAX_CELL_CODEPOINTS] + transcript.TRUNCATION_MARKER
    assert len(transcript._cells[0]) == transcript.MAX_CELL_CODEPOINTS
    transcript.feed("\r\x1b[2Kclean")
    assert transcript.current_line == "clean"
    transcript.feed("\r\x1b[2K" + source + "\x1bcreset")
    assert transcript.current_line == "reset"


RIGHT = "\x1b[C"
ZSH_PROMPT = ("\x1b[1m\x1b[7m%\x1b[27m\x1b[1m\x1b[0m" + " " * 19 +
              "\r \r\r\x1b[0m\x1b[27m\x1b[24m\x1b[J$ \x1b[K\x1b[?2004h")
# What each shell sent in a 20 column window as a command was typed past its edge,
# deleted back over it, typed again, edited at the start and run from the end.
# The next command prints text with no final newline.
SHELLS = {
    "zsh": ([
        ZSH_PROMPT, "e\x08echo abcdefghijklm \r\x1b[K", "n", "\r\x1b[K",
        "\x1b[A\x1b[19C\x1b[K\x1b[1B\r\x1b[K\x1b[A\x1b[19C", "y \r\x1b[Kz", "\rz0123456789", "\x1b[A\x1b[9D",
        "Xecho abcdefghijklyz0123456789\x1b[A\x1b[9D", "\x1b[1B\x1b[9C",
        "\x1b[?2004l\r\r\nzsh: command not found: Xecho\r\n" + ZSH_PROMPT,
        "p\x08printf foo\x1b[?2004l\r\r\nfoo" + ZSH_PROMPT,
    ], "$ Xecho abcdefghijklyz0123456789\nzsh: command not found: Xecho\n$ printf foo\nfoo%\n$"),
    "bash": ([
        "$ ", "echo abcdefghijklm \r", "n", "\r\x1b[K",
        "\x1b[A" + RIGHT * 19 + "\x1b[K\r\n\r\x1b[K\x1b[A" + RIGHT * 19, "y \rz", "0123456789",
        "\x1b[A\r" + RIGHT * 2, "Xecho abcdefghijklyz0123456789\x1b[A\r" + RIGHT * 3, "\r\n\r" + RIGHT * 12,
        "\r\nbash: Xecho: command not found\r\n$ ", "printf foo\r\nfoo$ ",
    ], "$ Xecho abcdefghijklyz0123456789\nbash: Xecho: command not found\n$ printf foo\nfoo$"),
    "ksh": ([
        "$ ", "echo abcdefghijklm", "n", "\x08 \x08",
        "\x1b[A\r\r\n  \x1b[Aecho abcdefghijkl \r\r\n\x1b[A\r\r\n  \x1b[Aecho abcdefghijkl", "yz", "0123456789",
        "\x1b[A\r$ ", "Xecho abcdefghijklyz0123456789\x1b[A\r$ X", "\r\n\ryz0123456789",
        "\r\n/bin/ksh: Xecho: not found\r\n$ ", "printf foo\r\nfoo$ ",
    ], "$ Xecho abcdefghijklyz0123456789\n/bin/ksh: Xecho: not found\n$ printf foo\nfoo$"),
    "tcsh": ([
        "> ", "echo abcdefghijklm \x08", "n", "\r\x1b[K", "\x1b[A\x1b[20G\x1b[K", "y \x08z", "0123456789",
        "\x1b[A\x1b[3G", "\x1b[20G\x1b[3G\x1b[1@X\x1b[20Glz\r\x1b[1@y\x1b[A X", "\x1b[20Gly\x1b[13G",
        "\r\r\nXecho: Command not found.\r\n> ", "printf foo\r\r\nfoo> ",
    ], "> Xecho abcdefghijklyz0123456789\nXecho: Command not found.\n> printf foo\nfoo>"),
}


@pytest.mark.parametrize("shell", SHELLS)
def test_command_typed_past_the_window_edge_stays_in_one_piece(shell):
    chunks, expected = SHELLS[shell]
    assert render("".join(chunks), 20) == expected
    # Ctrl+L and clear start by moving to the top of the screen.
    assert render("\x1b[H\x1b[2J" + "".join(chunks), 20) == expected
    # The same bytes can arrive in any number of pieces.
    transcript, output = TranscriptRenderer(), ""
    for number, char in enumerate("".join(chunks)):
        transcript.feed(char, None if number else 20)
        output += transcript.drain()
    assert output + transcript.current_line == expected


# What zsh sent in a 27 column window as a command was cut back to its first row.
ZSH_CUT = ("$ \x1b[K\x1b[?2004he\x08echo one two three four f \r\x1b[Ki\rive six seven eight nine te \r\x1b[Kn"
           "\rn eleven twelve\x1b[A\x1b[A\x1b[13D" + RIGHT * 24 +
           "\x1b[K\x1b[1B\r\x1b[K\x1b[1B\x1b[K\x1b[A\x1b[A\x1b[26C")


@pytest.mark.parametrize("raw", [
    ZSH_CUT + "f \r\x1b[Kn\rnew end\x1b[A\x08\x08\x08\x08\x08\x1b[?2004l\x1b[2B\r",
    # Ctrl+E moved to the empty second row just as Enter does, but the command went on there.
    ZSH_CUT + "f \r\x1b[K\x1b[K\x1b[A\x1b[2C\x1b[1B\rn\rnew end\x1b[?2004l\x1b[1B\r",
    "$ \x1b[Ke\x08echo one two three four f \r\x1b[Ki\rive six seven eight nine te \r\x1b[Kn\rn eleven twelve"
    "\x1b[A\x1b[A\x1b[13D" + "\x1b[1C" * 24 + "\x1b[1B\r\x1b[K\x1b[1B\x1b[K\x1b[An\rnew end\x1b[?2004l\x1b[1B\r",
    "$ echo one two three four f \rive six seven eight nine te \rn eleven twelve"
    "\x1b[A\x1b[A\r" + RIGHT * 26 + "\r\n\r\x1b[K\r\n\r\x1b[K\x1b[Anew end\r\n",
    "$ echo one two three four five six seven eight nine ten eleven twelve"
    "\x1b[A\x1b[A\r$ echo one two three four \r\n\r" + " " * 42 + "\x1b[A" + "\x08" * 15 + "new end\r\n",
    "$ echo one two three four f \x08ive six seven eight nine te \x08n eleven twelve"
    "\x1b[2A\x1b[3Gecho one two three four fi\r\x1b[K\x1b[27G n\r\x1b[K\x1b[Anew end\r\r\n",
], ids=["zsh from the first row", "zsh still typing", "zsh", "bash", "ksh", "tcsh"])
def test_output_after_a_shortened_command_is_a_new_line(raw):
    # At 27 columns, everything from the second row on was replaced before it was run.
    output = "one two three four fnew end\r\n$ "
    assert render(raw + output, 27) == "$ echo one two three four fnew end\none two three four fnew end\n$"


@pytest.mark.parametrize("ending", ["\r\n", "\x1bc", "\r\x1b[2Kdone\r\n"])
def test_device_that_does_not_know_the_width_edits_a_line_as_one_row(ending):
    # Such as a serial console. Shells that know the width never step back over the edge of a row.
    command = "switchport trunk allowed vlan 10,20"
    back = "\b" * len(command)
    # Ctrl+A, then typing: each key also redraws the rest of the command.
    typed = "SW1#" + command + back + "".join(key + command + back for key in "no ")
    assert render(typed + "\r\nSW1#", 20) == f"SW1#no {command}\nSW1#"
    assert render("SW1#switchport trunk all" + "\b \b" * 9 + "mode\r\n", 20) == "SW1#switchport mode\n"
    assert render("SW1#switchport trunk" + "\b \b" * 5 + "mode\r\n", 20) == "SW1#switchport mode\n"
    # The next line can come from a shell that does know it.
    assert render(typed + ending + "abcdefghijklmnopqrstUVW\rx", 20).endswith("abcdefghijklmnopqrstxVW")


def test_known_width_edits_only_the_row_the_cursor_is_on():
    assert render("abcdefghijKLM\rx\n", 10) == "abcdefghijxLM\n"
    assert render("abcdefghijKLM\x1b[2Kx\n", 10) == "abcdefghij\n   x\n"
    assert render("abcdefghijKLM\x1b[A\rX\x1b[K\n\n", 10) == "X         KLM\n"
    assert render("abcdefghijKLM\x1b[A\x1b[3G\x1b[2P\x1b[B\n", 10) == "abefghij  KLM\n"
    assert render("abcdefghijKLM\x1b[A\x1b[3G\x1b[2@\x1b[B\n", 10) == "ab  cdefghKLM\n"
    assert render("abcdefghijKLM\x1b[A\x1b[99C!\x1b[B\n", 10) == "abcdefghi!KLM\n"
    assert render("abcdefghijKLM\x1b[99D\x1b[1K-\n", 10) == "abcdefghij-LM\n"
    # A full row keeps the cursor on its last character until more arrives.
    assert render("abcdefghij\rX\n", 10) == "Xbcdefghij\n"
    assert render("abcdefghij\x1b[KK\n", 10) == "abcdefghijK\n"
    # A wide character that does not fit starts the next row, without leaving a gap.
    assert render("abcdefghi界\rX\n", 10) == "abcdefghiX\n"
    assert render("abcdefghi界K\n", 10) == "abcdefghi界K\n"
    assert render("abcdefghijKLM\x1b[A\x1b[3G\x1b[JX\n", 10) == "abX\n"
    assert render("abcdefghijKLM\x1b[3G\x1b[JX\n", 10) == "abcdefghijKLX\n"
    # Devices that take no notice of the width delete straight back over the edge.
    assert render("abcdefghijK\b \b\b\bX\r\nnext", 10) == "abcdefghXj\nnext"


def test_rows_from_a_full_screen_program_do_not_run_into_each_other():
    # It moves to the top, then draws over a line that had wrapped.
    assert render("abcdefghijKLM\x1b[Hone\x1b[K\r\ntwo\r\nthree\r\n", 10) == "one       KLM\ntwo\nthree\n"
    # A long line in the program wraps too, and the next one still starts afresh.
    assert render("\x1b[2;1Habcdefghijklm\r\n0123456789abc\x1b[1;1Hone\r\ntwo\n", 10) == (
        "abcdefghijklm\none3456789abc\ntwo\n")
    # Text that would have begun another line does not carry that over to the next one.
    assert render("\x1b[HabcdefghijKLM\x1b[2K\r\nnext", 10) == "abcdefghij\nnext"
    # A clock in the corner, or a full reset, puts the cursor back where it was.
    for sequence in ("\x1b7\x1b[1;1H\x1b8", "\x1b[s\x1b[1;1H\x1b[u"):
        assert render(f"abcdefghij{sequence}KLM\x1b[A\rX\n\n", 10) == "XbcdefghijKLM\n"
    assert render("\x1b[1;1H\x1bcabcdefghijKLM\x1b[A\rX\n\n", 10) == "XbcdefghijKLM\n"
    for column in (1, 5):
        assert render(f"\x1b[1;{column}Habc\r\nabcdefghijKLM\x1b[A\rX\n\n", 10) == (
            " " * (column - 1) + "abc\nXbcdefghijKLM\n")


def test_width_can_change_during_a_recording():
    transcript = TranscriptRenderer()
    transcript.feed("abcdefghijKLM\r", 10)
    transcript.feed("X\r\n0123456789", 20)
    transcript.feed("ABCDE\rY\n")
    assert transcript.drain() == "abcdefghijXLM\nY123456789ABCDE\n"


def test_overlong_line_continues_when_the_width_is_known():
    # A progress display wider than the window never returns to its first row.
    text = "".join(f"{number:07d}" for number in range(10000))
    output = render(text + "\r\nnext\r\n", 100)
    first, *rest = output.split("\n")
    assert len(first) == 16300 + len(TranscriptRenderer.CONTINUATION_MARKER)
    assert output.replace(TranscriptRenderer.CONTINUATION_MARKER + "\n", "") == text + "\nnext\n"
    assert TranscriptRenderer.TRUNCATION_MARKER not in output
    assert render("界" * 9000 + "\n", 101).replace(TranscriptRenderer.CONTINUATION_MARKER + "\n", "") == "界" * 9000 + "\n"


def test_repeated_characters_are_expanded():
    assert render("Name-\x1b[9bStatus\r\n") == "Name----------Status\n"
    assert render("界\x1b[2b|\n") == "界界界|\n"
    assert render("界\x1b[4b|\n", 5) == "界界界界界|\n"
    # No more than a row at a time, or a few bytes could hide everything else.
    assert render("\x1b[5bx\x1b[99999b\n") == "x" * 513 + "\n"
    assert render("x\x1b[99999b\n", 40) == "x" * 41 + "\n"


def test_whole_lines_match_text_drawn_piece_by_piece(monkeypatch):
    raw = "plain\r\ntrailing  \n\r\n  \r\nZürich │ 10.0.0.1\r\n" + "long " * 500 + "\r\nédité\bE\r\n\x1b[31mred\x1b[0m\r\nend"
    fast = [render(raw, columns) for columns in (None, 20)]
    monkeypatch.setattr(transcript_module, "_LINES", re.compile("(?!)"))
    assert [render(raw, columns) for columns in (None, 20)] == fast == ["\n".join([
        "plain", "trailing", "", "", "Zürich │ 10.0.0.1", ("long " * 500).rstrip(), "éditE", "red", "end"])] * 2
    # These are drawn together without looking up how wide each one is.
    narrow = re.compile(transcript_module._NARROW)
    assert all(wcwidth(char) == 1 for char in map(chr, range(0x3000)) if narrow.match(char))
