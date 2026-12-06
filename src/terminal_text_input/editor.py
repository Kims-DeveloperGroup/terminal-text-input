"""Editable Unicode text and cell-coordinate views for terminal fields."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from dataclasses import dataclass, field
from itertools import islice

import regex

from ._hangul import hangul_kind


_ENDING = re.compile(r"\r\n|\r|\n")
_GRAPHEME = regex.compile(r"\X")
_PICTOGRAPH = regex.compile(r"\p{Extended_Pictographic}")
_EMOJI = regex.compile(r"\p{Emoji}")
_MARKS = {"Mn", "Mc", "Me", "Cf"}
_CONTROLS = {"Cc", "Cf", "Cs"}
_VERTICAL_STEP = {"up": -1, "down": 1, "page_up": -1, "page_down": 1}
_OFFSCREEN_CACHED_LINES = 64
_EARLY_LIMIT = 1024
_PREFIX_LIMIT = 4096


def document_line_count(text: str) -> int:
    """Count original line endings without an extra line after a final ending."""
    return sum(1 for _ in _ENDING.finditer(text)) + int(bool(text and text[-1] not in "\r\n"))


def _component_width(grapheme: str) -> int:
    normalized = unicodedata.normalize("NFC", grapheme)
    bases = [
        char for char in normalized
        if unicodedata.category(char) not in _MARKS and not "🏻" <= char <= "🏿"
    ]
    modifiers = sum("🏻" <= char <= "🏿" for char in normalized)
    if not bases:
        return 2 * modifiers
    cells = hangul_cells = 0
    for char in bases:
        width = 2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1
        if hangul_kind(char) is None:
            cells += width
        else:
            hangul_cells += width
    # Conjoining Hangul bases share a syllable's cells. A visible character
    # or unsupported emoji modifier beside them retains its own width.
    cells += min(2, hangul_cells)
    base = bases[0]
    if (
        ("\ufe0f" in grapheme and _EMOJI.fullmatch(base))
        or ("\u20e3" in grapheme and base in "#*0123456789")
        or (len(bases) == 2 and all("🇦" <= char <= "🇿" for char in bases))
    ):
        cells = max(cells, 2)
    if modifiers and all(_PICTOGRAPH.fullmatch(char) for char in bases):
        cells = max(cells, 2)
        modifiers = max(0, modifiers - len(bases))
    return cells + 2 * modifiers


def _width(grapheme: str, joined_emoji: bool) -> int:
    if len(grapheme) == 1:
        char = grapheme[0]
        if " " <= char <= "~":
            return 1
        if "가" <= char <= "힣":
            return 2
    parts = grapheme.split("\u200d")
    cells = tuple(_component_width(part) for part in parts)
    if joined_emoji and len(parts) > 1 and all(_PICTOGRAPH.match(part) for part in parts):
        return max(cells)
    return sum(cells)


def editor_display_width(text: str, *, joined_emoji: bool = False) -> int:
    """Measure printable text, optionally using one glyph for joined emoji."""
    return sum(_width(match.group(), joined_emoji) for match in _GRAPHEME.finditer(text))


def _printable(grapheme: str) -> str:
    if grapheme == "\t":
        return "    "
    if grapheme.isascii() and grapheme.isprintable():
        return grapheme
    if len(grapheme) > 1 and any(hangul_kind(char) is not None for char in grapheme):
        grapheme = unicodedata.normalize("NFC", grapheme)
    return "".join(
        "�" if (unicodedata.category(char) in _CONTROLS and char != "\u200d")
        or char in "\u2028\u2029" else char
        for char in grapheme
    )


def _unit_cells(unit: str, joined_emoji: bool) -> int:
    if unit == "    ":
        return 4
    if "�" in unit:
        # Replacing a control can split a source cluster into several display clusters.
        return editor_display_width(unit, joined_emoji=joined_emoji)
    return _width(unit, joined_emoji)


@dataclass(frozen=True, slots=True)
class TextInputView:
    """Display rows and an optional zero-based hardware cursor within them."""

    rows: tuple[str, ...]
    cursor: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class TextInputViewport:
    """The scroll positions and content width of a text field's viewport."""

    first_line: int
    horizontal: int
    content_width: int

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in (self.first_line, self.horizontal, self.content_width)):
            raise ValueError("viewport values must be nonnegative integers")


_DisplayProjection = tuple[tuple[int, ...], tuple[str, ...], tuple[int, ...]]


def _bounded_projection(
    text: str, start: int, stop: int, right: int, caret: int | None,
    selection_end: int, joined_emoji: bool,
) -> _DisplayProjection | None:
    """Project complete source graphemes through the first off-screen glyph."""
    offsets = [0]
    display: list[str] = []
    columns = [0]
    right_edge = right if caret is None else None
    # A single complete grapheme can span many source offsets and still occupy
    # one cell. Bound the number of matches examined so its suffix stays visible.
    for match in islice(_GRAPHEME.finditer(text, start, stop), _PREFIX_LIMIT):
        offset = match.end() - start
        if right_edge is None and caret is not None and offset > caret:
            # The focused window can scroll as far right as the projected caret.
            right_edge = columns[-1] + right
        unit = _printable(match.group())
        offsets.append(offset)
        display.append(unit)
        columns.append(columns[-1] + _unit_cells(unit, joined_emoji))
        if right_edge is not None and columns[-1] > right_edge and offset >= selection_end:
            break
    else:
        if offsets[-1] != stop - start:
            return None
    return tuple(offsets), tuple(display), tuple(columns)


@dataclass(slots=True)
class _LineProjection:
    source: str
    offsets: tuple[int, ...] = field(init=False)
    display: tuple[str, ...] | None = None
    widths: dict[bool, tuple[int, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.offsets = (0, *(match.end() for match in _GRAPHEME.finditer(self.source)))

    def cells(self, joined_emoji: bool) -> tuple[tuple[str, ...], tuple[int, ...]]:
        if self.display is None:
            self.display = tuple(
                _printable(self.source[left:right])
                for left, right in zip(self.offsets, self.offsets[1:])
            )
        if joined_emoji not in self.widths:
            columns = [0]
            for unit in self.display:
                columns.append(columns[-1] + _unit_cells(unit, joined_emoji))
            self.widths[joined_emoji] = tuple(columns)
        return self.display, self.widths[joined_emoji]


@dataclass(frozen=True, slots=True)
class _RowMarker:
    index: int
    text: str
    cells: int = 1
    before_caret: bool = True


def _selection_markers(
    offsets: tuple[int, ...], start: int, ending: str, selection: tuple[int, int] | None,
) -> tuple[_RowMarker, ...]:
    if selection is None:
        return ()
    first, last = selection
    stop = start + offsets[-1]
    newline_selected = bool(ending) and first <= stop < last
    if not newline_selected and (first >= stop or last <= start or start == stop):
        return ()
    left = bisect_left(offsets, max(0, first - start))
    opening = _RowMarker(left, "⟦")
    if newline_selected:
        end = len(offsets) - 1
        return opening, _RowMarker(end, "↵", before_caret=False), _RowMarker(end, "⟧", before_caret=False)
    return opening, _RowMarker(bisect_left(offsets, min(offsets[-1], last - start)), "⟧")


def _clip_units(
    units: tuple[str, ...], columns: tuple[int, ...],
    first_unit: int, end_unit: int, left: int, right: int,
) -> str:
    first = bisect_left(columns, left, first_unit, end_unit + 1)
    last = max(first, bisect_right(columns, right, first_unit, end_unit + 1) - 1)
    partial = 0
    if first > first_unit and first <= end_unit and columns[first] > left:
        partial = max(0, min(columns[first], right) - left)
    return " " * partial + "".join(units[first:last])


def _visible_row(
    units: tuple[str, ...], columns: tuple[int, ...], markers: tuple[_RowMarker, ...],
    left: int, width: int,
) -> str:
    right = left + width
    parts = []
    index = shift = 0
    for marker in markers:
        parts.append(_clip_units(units, columns, index, marker.index, left - shift, right - shift))
        position = columns[marker.index] + shift
        if left <= position and position + marker.cells <= right:
            parts.append(marker.text)
        elif position < left < position + marker.cells:
            parts.append(" " * min(width, position + marker.cells - left))
        index = marker.index
        shift += marker.cells
    parts.append(_clip_units(units, columns, index, len(units), left - shift, right - shift))
    return "".join(parts)


class TextInput:
    """Store exact source text, selection and viewport state for one terminal field."""

    def __init__(self, text: str = "", cursor: int = 0, *, multiline: bool = True) -> None:
        self._multiline = multiline
        self._validate_text(text)
        self._text = text
        self._preferred_column: int | None = None
        self.cursor = cursor
        self.anchor: int | None = None
        self._first_line = 0
        self._horizontal = 0
        self._content_width = 0
        self._lines: list[tuple[int, int, str]] = []
        self._starts: list[int] = []
        self._projected: OrderedDict[int, _LineProjection] = OrderedDict()
        self._cache_limit = _OFFSCREEN_CACHED_LINES

    @property
    def text(self) -> str:
        return self._text

    @property
    def cursor(self) -> int:
        return self._cursor

    @cursor.setter
    def cursor(self, offset: int) -> None:
        if type(offset) is not int or not 0 <= offset <= len(self._text):
            raise ValueError("cursor must be a source offset")
        self._cursor = offset
        self._preferred_column = None

    @property
    def selection(self) -> tuple[int, int] | None:
        if self.anchor is None or self.cursor == self.anchor:
            return None
        first, last = sorted((self.anchor, self.cursor))
        return self._boundary(first, -1), self._boundary(last, 1)

    def lines(self) -> list[tuple[int, int, str]]:
        """Return source spans and exact endings for the logical lines."""
        return list(self._indexed_lines())

    def line_index(self) -> int:
        return self._line_at(self.cursor)

    def viewport_state(self) -> TextInputViewport:
        """Capture the visual state before attempting a presentation."""
        return TextInputViewport(self._first_line, self._horizontal, self._content_width)

    def restore_viewport(self, state: TextInputViewport) -> None:
        """Restore scrolling after an undisplayed frame while retaining text and edits."""
        if type(state) is not TextInputViewport:
            raise TypeError("restore_viewport requires a TextInputViewport")
        self._first_line = state.first_line
        self._horizontal = state.horizontal
        self._content_width = state.content_width

    def replace_selection(self, value: str) -> None:
        self._validate_text(value)
        start, end = self.selection or (self.cursor, self.cursor)
        if self._text[start:end] != value:
            updated = self._text[:start] + value + self._text[end:]
            self._update_line_index(start, end, value)
            self._text = updated
        self.cursor = start + len(value)
        if 0 < self.cursor < len(self._text) and self._text[self.cursor - 1:self.cursor + 1] == "\r\n":
            self.cursor += 1
        elif not value:
            self.cursor = self._boundary(self.cursor, 1)
        self.anchor = None

    def newline(self, text: str = "") -> None:
        start, stop = self.selection or (self.cursor, self.cursor)
        lines = self._indexed_lines()
        _, _, ending = lines[self._line_at(start)]
        preferred = ending or next((line[2] for line in lines if line[2]), "\n")
        left = text[-1:] or self._text[max(0, start - 1):start]
        right = self._text[stop:stop + 1]
        if (left == "\r" and preferred == "\n") or (preferred == "\r" and right == "\n"):
            # Ensure Enter contributes a distinct break next to a lone CR or LF.
            preferred = "\r\n"
        self.replace_selection(text + preferred)

    def delete(self, backwards: bool) -> None:
        if self.selection is None:
            self.anchor = self._adjacent(-1 if backwards else 1)
        self.replace_selection("")

    def move(self, key: str, *, selecting: bool = False, page: int = 8) -> None:
        origin = self.cursor
        if not selecting:
            self.anchor = None
        if key in {"left", "right"}:
            self.cursor = self._adjacent(-1 if key == "left" else 1)
        elif key in _VERTICAL_STEP:
            self._move_vertical(_VERTICAL_STEP[key] * (page if key.startswith("page_") else 1))
        elif key in {"home", "ctrl_a", "end", "ctrl_e"}:
            start, end, _ = self._indexed_lines()[self.line_index()]
            self.cursor = start if key in {"home", "ctrl_a"} else end
        else:
            raise ValueError("unknown movement key")
        if selecting and self.anchor is None and self.cursor != origin:
            self.anchor = self._boundary(origin, -1 if self.cursor > origin else 1)

    def delete_line_part(self, key: str) -> None:
        if key not in {"ctrl_u", "ctrl_k", "ctrl_w"}:
            raise ValueError("unknown deletion key")
        if self.selection is None:
            start, end, _ = self._indexed_lines()[self.line_index()]
            if key == "ctrl_w":
                prior = re.search(r"\S+\s*$", self._text[start:self.cursor])
                self.anchor = start + prior.start() if prior else start
            else:
                self.anchor = start if key == "ctrl_u" else end
        self.replace_selection("")

    def render(
        self, width: int, height: int, *, native_caret: bool = False, line_numbers: bool = False,
        joined_emoji: bool = False,
    ) -> TextInputView:
        """Project the visible field without changing source text or offsets."""
        if width < 1 or height < 1:
            raise ValueError("input viewport dimensions must be positive")
        lines = self._indexed_lines()
        current = self.line_index()
        self._cache_limit = min(height, len(lines)) + _OFFSCREEN_CACHED_LINES
        if len(self._projected) > self._cache_limit and current in self._projected:
            self._projected.move_to_end(current)
        while len(self._projected) > self._cache_limit:
            self._projected.popitem(last=False)
        self._first_line = min(max(0, self._first_line, current - height + 1), current)
        number_width = len(str(len(lines)))
        prefix_width = number_width + 2 if line_numbers and width >= max(10, number_width + 3) else 0
        content_width = width - prefix_width
        if content_width != self._content_width:
            self._horizontal = 0
            self._content_width = content_width
        selection = self.selection

        start, _, ending = lines[current]
        source_cursor = self.cursor - start
        offsets, units, columns = self._display_projection(
            current, content_width, source_cursor, selection, joined_emoji,
        )
        markers = _selection_markers(offsets, start, ending, selection)
        visible, cursor_column = self._focused_row(
            offsets, units, columns, markers, source_cursor, content_width, native_caret,
        )
        frame = []
        for index in range(self._first_line, min(len(lines), self._first_line + height)):
            if index == current:
                row = visible
            else:
                start, _, ending = lines[index]
                offsets, units, columns = self._display_projection(
                    index, self._horizontal + content_width, None, selection, joined_emoji,
                )
                markers = _selection_markers(offsets, start, ending, selection)
                row = _visible_row(units, columns, markers, self._horizontal, content_width)
            prefix = f"{index + 1:>{number_width}} {'>' if index == current else ' '}" if prefix_width else ""
            frame.append(prefix + row)
        frame.extend("" for _ in range(height - len(frame)))
        cursor = (current - self._first_line, prefix_width + cursor_column) if native_caret else None
        return TextInputView(tuple(frame), cursor)

    def _focused_row(
        self, offsets: tuple[int, ...], units: tuple[str, ...], columns: tuple[int, ...],
        markers: tuple[_RowMarker, ...], source_cursor: int, width: int, native_caret: bool,
    ) -> tuple[str, int]:
        index = bisect_right(offsets, source_cursor) - 1
        before_count = sum(
            marker.index < index or (marker.index == index and marker.before_caret)
            for marker in markers
        )
        preceding, following = markers[:before_count], markers[before_count:]
        caret = columns[index] + sum(marker.cells for marker in preceding)
        reserve = min(width, 2) if native_caret else 1
        has_suffix = index < len(units) or bool(following)
        if native_caret and has_suffix:
            immediate = following[0].cells if following and following[0].index == index else columns[index + 1] - columns[index]
            if reserve + immediate <= width:
                reserve += immediate
            if width >= 2:
                markers = (*preceding, _RowMarker(index, "\u3000", 2), *following)
        elif not native_caret:
            markers = (*preceding, _RowMarker(index, "▏"), *following)
        keep_marker = bool(width > reserve and preceding and preceding[-1].index == index)
        self._horizontal = min(max(0, self._horizontal, caret - width + reserve), caret - keep_marker)
        return _visible_row(units, columns, markers, self._horizontal, width), caret - self._horizontal

    def _validate_text(self, text: str) -> None:
        if type(text) is not str:
            raise TypeError("input text must be a string")
        if not self._multiline and _ENDING.search(text):
            raise ValueError("single-line input cannot contain line endings")

    def _indexed_lines(self) -> list[tuple[int, int, str]]:
        if not self._lines:
            start = 0
            for newline in _ENDING.finditer(self._text):
                self._lines.append((start, newline.start(), newline.group()))
                start = newline.end()
            self._lines.append((start, len(self._text), ""))
            self._starts = [start for start, _, _ in self._lines]
        return self._lines

    def _update_line_index(self, start: int, end: int, value: str) -> None:
        if not self._lines:
            return
        index = self._line_at(start)
        line_start, line_stop, ending = self._lines[index]
        joins_crlf = not value and self._text[start - 1:start] == "\r" and self._text[end:end + 1] == "\n"
        if end > line_stop or _ENDING.search(value) or joins_crlf:
            self._lines.clear()
            self._starts.clear()
            self._projected.clear()
            return
        self._projected.pop(index, None)
        delta = len(value) - (end - start)
        self._lines[index] = (line_start, line_stop + delta, ending)
        if delta:
            for later in range(index + 1, len(self._lines)):
                first, last, newline = self._lines[later]
                self._lines[later] = (first + delta, last + delta, newline)
                self._starts[later] = first + delta

    def _line_at(self, position: int) -> int:
        self._indexed_lines()
        return bisect_right(self._starts, position) - 1

    def _display_projection(
        self, line: int, right: int, caret: int | None,
        selection: tuple[int, int] | None, joined_emoji: bool,
    ) -> _DisplayProjection:
        start, stop, ending = self._indexed_lines()[line]
        if (
            line not in self._projected and stop - start > _PREFIX_LIMIT
            and right <= _EARLY_LIMIT and (caret is None or caret <= _EARLY_LIMIT)
        ):
            selection_end: int | None = 0
            if selection is not None and selection[0] < stop + len(ending) and selection[1] > start:
                first, last = selection
                selection_end = last - start if start <= first and last <= stop else None
            if selection_end is not None and selection_end <= _EARLY_LIMIT:
                bounded = _bounded_projection(self._text, start, stop, right, caret, selection_end, joined_emoji)
                if bounded is not None:
                    return bounded
        projection = self._projection(line)
        units, columns = projection.cells(joined_emoji)
        return projection.offsets, units, columns

    def _projection(self, line: int) -> _LineProjection:
        projection = self._projected.get(line)
        if projection is None:
            start, stop, _ = self._indexed_lines()[line]
            projection = _LineProjection(self._text[start:stop])
            self._projected[line] = projection
        else:
            self._projected.move_to_end(line)
        if len(self._projected) > self._cache_limit:
            self._projected.popitem(last=False)
        return projection

    def _boundary(self, position: int, delta: int) -> int:
        line = self._line_at(position)
        start, end, ending = self._indexed_lines()[line]
        if position > end:
            return end if delta < 0 else end + len(ending)
        return self._line_boundary(line, position, delta)

    def _line_boundary(self, line: int, position: int, delta: int) -> int:
        start, end, _ = self._indexed_lines()[line]
        if position in {start, end} or self._text[position - 1:position + 1].isascii():
            return position
        if line not in self._projected and end - start > _PREFIX_LIMIT and position - start <= _EARLY_LIMIT:
            for match in _GRAPHEME.finditer(self._text, start, end):
                if match.end() >= position:
                    return match.end() if delta > 0 or match.end() == position else match.start()
        offsets = self._projection(line).offsets
        relative = position - start
        index = bisect_left(offsets, relative) if delta > 0 else bisect_right(offsets, relative) - 1
        return start + offsets[index]

    def _adjacent(self, delta: int) -> int:
        line = self.line_index()
        lines = self._indexed_lines()
        start, end, ending = lines[line]
        if delta < 0 and self.cursor == start:
            return lines[line - 1][1] if line else start
        if delta > 0 and self.cursor >= end:
            return end + len(ending)
        return self._line_boundary(line, self.cursor + delta, delta)

    def _move_vertical(self, step: int) -> None:
        lines = self._indexed_lines()
        current = self.line_index()
        if self._preferred_column is None:
            offsets = self._projection(current).offsets
            self._preferred_column = bisect_right(offsets, self.cursor - lines[current][0]) - 1
        target = min(max(0, current + step), len(lines) - 1)
        offsets = self._projection(target).offsets
        self._cursor = lines[target][0] + offsets[min(self._preferred_column, len(offsets) - 1)]
