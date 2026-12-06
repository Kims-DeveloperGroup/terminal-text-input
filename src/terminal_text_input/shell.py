"""Story-compatible single-line editing and terminal projection."""

from __future__ import annotations

import unicodedata
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import dataclass

from ._hangul import hangul_kind

# Adapted from Story's interactive terminal, Apache-2.0.
def _character_width(character: str) -> int:
    if unicodedata.combining(character) or unicodedata.category(character) in {"Cf", "Mn", "Me"}:
        return 0
    return 2 if unicodedata.east_asian_width(character) in {"W", "F"} else 1


def _safe_display(text: str) -> str:
    parts = []
    for character in text:
        if unicodedata.category(character) in {"Cc", "Cf", "Cs"} or character in "\u2028\u2029":
            value = ord(character)
            if value <= 0xFF:
                character = f"\\x{value:02x}"
            elif value <= 0xFFFF:
                character = f"\\u{value:04x}"
            else:
                character = f"\\U{value:08x}"
        parts.append(character)
    return "".join(parts)


def _joins(previous: str, character: str) -> bool:
    """Apply Hangul syllable joining and retain attached combining marks."""

    left, right = hangul_kind(previous), hangul_kind(character)
    return (
        (left == "L" and right in {"L", "V", "LV", "LVT"})
        or (left in {"LV", "V"} and right in {"V", "T"})
        or (left in {"LVT", "T"} and right == "T")
        or unicodedata.category(character) in {"Mn", "Mc", "Me"}
    )


@dataclass(frozen=True, slots=True)
class InputTextUnit:
    """One editable unit retaining exact source boundaries and safe display."""

    start: int
    end: int
    display: str

    @property
    def cells(self) -> int:
        cells = sum(_character_width(character) for character in self.display)
        # A conjoining Hangul unit occupies one syllable block even when an
        # archaic jamo sequence has no single precomposed NFC code point.
        if any(hangul_kind(character) is not None for character in self.display):
            return min(2, cells)
        return cells


def _source_spans(text: str) -> Iterator[tuple[int, int]]:
    start = 0
    for end in range(1, len(text) + 1):
        if end < len(text) and _joins(text[end - 1], text[end]):
            continue
        yield start, end
        start = end


def input_text_units(text: str) -> Iterator[InputTextUnit]:
    """Project Hangul units without modifying the caller's original string."""

    for start, end in _source_spans(text):
        source = text[start:end]
        display = (
            unicodedata.normalize("NFC", source)
            if any(hangul_kind(character) is not None for character in source)
            else source
        )
        yield InputTextUnit(start, end, _safe_display(display))


def _input_text_boundaries(text: str) -> tuple[int, ...]:
    """Return source offsets suitable for cursor movement and deletion."""

    return (0, *(end for _, end in _source_spans(text)))


def _align_input_cursor(text: str, cursor: int) -> int:
    """Resolve an existing interior source offset to its unit's end."""

    boundaries = _input_text_boundaries(text)
    return boundaries[bisect_left(boundaries, cursor)]


def project_input_text(text: str, cursor: int, *, caret_slot: bool = False) -> tuple[str, int]:
    """Map the original cursor, optionally reserving display-only insertion room.

    The two-cell slot precedes a nonempty suffix and does not represent native
    composition state or become part of the caller's text or cursor offsets.
    """

    parts: list[str] = []
    offset = 0
    projected_cursor: int | None = None
    for unit in input_text_units(text):
        if projected_cursor is None and cursor <= unit.start:
            projected_cursor = offset
        parts.append(unit.display)
        offset += len(unit.display)
        if projected_cursor is None and cursor <= unit.end:
            projected_cursor = offset
    display = "".join(parts)
    projected_cursor = offset if projected_cursor is None else projected_cursor
    if caret_slot and projected_cursor < len(display):
        # One atomic fullwidth blank keeps the next source glyph beyond a
        # two-cell composition area without inventing characters in the buffer.
        display = display[:projected_cursor] + "\u3000" + display[projected_cursor:]
    return display, projected_cursor


def edit_line(
    text: str, cursor: int, action: str, *, value: str | None = None,
) -> tuple[str, int]:
    """Edit a Story-compatible line using literal source and code-point offsets.

    Text events carry one delivered code point. Interior cursors align forward
    before edits, as in the shell's existing immutable state transitions.
    """
    if type(text) is not str or type(cursor) is not int:
        raise TypeError("text must be a string and cursor must be an integer")
    if not 0 <= cursor <= len(text):
        raise ValueError("cursor must identify a source offset")
    if action == "text":
        if type(value) is not str or len(value) != 1:
            raise ValueError("text input requires one code point")
    elif value is not None:
        raise ValueError("only text input carries a value")
    if action == "home":
        return text, 0
    if action == "end":
        return text, len(text)
    if action not in {"text", "left", "right", "backspace", "delete"}:
        raise ValueError(f"unknown line edit {action!r}")

    boundaries = _input_text_boundaries(text)
    position = bisect_left(boundaries, cursor)
    aligned = boundaries[position]
    if action == "text":
        assert value is not None
        updated = text[:aligned] + value + text[aligned:]
        return updated, _align_input_cursor(updated, aligned + 1)
    if action == "left":
        return text, boundaries[max(0, position - 1)]
    if action == "right":
        return text, boundaries[min(len(boundaries) - 1, position + 1)]
    if action == "backspace" and position:
        start = boundaries[position - 1]
        return text[:start] + text[aligned:], start
    if action == "delete" and position < len(boundaries) - 1:
        return text[:aligned] + text[boundaries[position + 1]:], aligned
    return text, cursor
