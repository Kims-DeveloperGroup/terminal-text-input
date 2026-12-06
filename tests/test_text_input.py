import unittest
from unicodedata import east_asian_width

from terminal_text_input import (
    TextInput,
    document_line_count,
    edit_line,
    input_text_units,
    project_input_text,
)


class ShellTextInputTests(unittest.TestCase):
    def test_hangul_projection_preserves_source_offsets_and_compatibility_jamo(self) -> None:
        source = "A한가ㄱㅏe\u0301"
        units = tuple(input_text_units(source))
        self.assertEqual(
            [(unit.start, unit.end, unit.display, unit.cells) for unit in units],
            [
                (0, 1, "A", 1),
                (1, 4, "한", 2),
                (4, 5, "가", 2),
                (5, 6, "ㄱ", 2),
                (6, 7, "ㅏ", 2),
                (7, 9, "e\u0301", 1),
            ],
        )
        self.assertEqual(
            [source[unit.start:unit.end] for unit in units],
            ["A", "한", "가", "ㄱ", "ㅏ", "e\u0301"],
        )
        self.assertEqual(project_input_text(source, 0, caret_slot=True), ("\u3000A한가ㄱㅏe\u0301", 0))
        self.assertEqual(project_input_text(source, 2, caret_slot=True), ("A한\u3000가ㄱㅏe\u0301", 2))
        self.assertEqual(project_input_text(source, 4), ("A한가ㄱㅏe\u0301", 2))
        self.assertEqual(project_input_text(source, len(source), caret_slot=True), ("A한가ㄱㅏe\u0301", 7))

    def test_line_edits_align_interior_offsets_and_keep_literal_text(self) -> None:
        source = "A한가Z"
        self.assertEqual(edit_line(source, 2, "text", value="마"), ("A한마가Z", 5))
        self.assertEqual(edit_line(source, 2, "left"), (source, 1))
        self.assertEqual(edit_line(source, 2, "right"), (source, 5))
        self.assertEqual(edit_line(source, 2, "backspace"), ("A가Z", 1))
        self.assertEqual(edit_line(source, 2, "delete"), ("A한Z", 4))
        self.assertEqual(edit_line(source, 2, "home"), (source, 0))
        self.assertEqual(edit_line(source, 2, "end"), (source, len(source)))
        self.assertEqual(edit_line(source, 0, "backspace"), (source, 0))
        self.assertEqual(edit_line(source, len(source), "delete"), (source, len(source)))
        self.assertEqual(edit_line("ㄱㅏ", 1, "delete"), ("ㄱ", 1))

    def test_shell_projection_escapes_controls_and_maps_escaped_offsets(self) -> None:
        source = "가\x1b[31m\n\u2028\u200d나"
        display, offset = project_input_text(source, len(source) - 1, caret_slot=True)
        self.assertEqual(display, "가\\x1b[31m\\x0a\\u2028\\u200d\u3000나")
        self.assertEqual(display[offset:], "\u3000나")
        self.assertEqual(edit_line(source, len(source), "left"), (source, len(source) - 1))


class EditorTextInputTests(unittest.TestCase):
    def test_document_edits_keep_original_line_endings_and_grapheme_selection(self) -> None:
        source = "첫\u0301\r\n한🇰🇷👩\u200d💻\r끝\n"
        editor = TextInput(source)
        self.assertEqual(document_line_count(source), 3)
        self.assertEqual(document_line_count(""), 0)
        self.assertEqual(document_line_count("앞\r\n끝"), 2)
        self.assertEqual(
            tuple(editor.lines()),
            ((0, 2, "\r\n"), (4, 12, "\r"), (13, 14, "\n"), (15, 15, "")),
        )

        editor.move("down")
        self.assertEqual((editor.line_index(), editor.cursor), (1, 4))
        editor.move("right")
        self.assertEqual(editor.cursor, 7)
        editor.move("right", selecting=True)
        self.assertEqual(editor.selection, (7, 9))
        editor.delete(backwards=True)
        self.assertEqual((editor.text, editor.cursor), ("첫\u0301\r\n한👩\u200d💻\r끝\n", 7))
        editor.delete(backwards=False)
        self.assertEqual((editor.text, editor.cursor), ("첫\u0301\r\n한\r끝\n", 7))

        editor.move("home")
        editor.move("left")
        self.assertEqual(editor.cursor, 2)
        editor.move("right")
        self.assertEqual(editor.cursor, 4)
        editor.newline()
        self.assertEqual((editor.text, editor.cursor), ("첫\u0301\r\n\r한\r끝\n", 5))

    def test_sequential_text_events_keep_the_exact_insertion_site(self) -> None:
        editor = TextInput("🚀끝")
        for character in "👩\u200d💻한":
            editor.replace_selection(character)
        self.assertEqual((editor.text, editor.cursor), ("👩\u200d💻한🚀끝", 6))

        editor.move("left", selecting=True)
        self.assertEqual(editor.selection, (3, 6))
        editor.replace_selection("한")
        self.assertEqual((editor.text, editor.cursor), ("👩\u200d💻한🚀끝", 4))
        editor.move("end")
        editor.delete_line_part("ctrl_u")
        self.assertEqual((editor.text, editor.cursor), ("", 0))

    def test_single_line_input_places_native_caret_before_a_display_only_slot(self) -> None:
        source = "가나다라"
        editor = TextInput(source, multiline=False)
        first = editor.render(12, 1, native_caret=True)
        self.assertEqual((first.rows, first.cursor), (("\u3000가나다라",), (0, 0)))

        editor.move("right")
        editor.move("right")
        middle = editor.render(12, 1, native_caret=True)
        self.assertEqual((middle.rows, middle.cursor), (("가나\u3000다라",), (0, 4)))
        self.assertEqual(editor.render(12, 1).rows, ("가나▏다라",))
        self.assertEqual((editor.text, editor.cursor), (source, 2))

        editor.replace_selection("마")
        self.assertEqual((editor.text, editor.cursor), ("가나마다라", 3))
        editor.move("end")
        last = editor.render(12, 1, native_caret=True)
        self.assertEqual((last.rows, last.cursor), (("가나마다라",), (0, 10)))

    def test_narrow_view_keeps_cursor_on_screen_and_resize_recovers_the_suffix(self) -> None:
        source = "앞줄\n가나다라\n끝줄"
        editor = TextInput(source)
        editor.move("down")
        editor.move("right")
        editor.move("right")

        narrow = editor.render(1, 1, native_caret=True)
        self.assertEqual(len(narrow.rows), 1)
        self.assertEqual(narrow.cursor, (0, 0))
        self.assertNotIn("\u3000", narrow.rows[0])

        wider = editor.render(16, 3, native_caret=True, line_numbers=True)
        position = wider.cursor
        assert position is not None
        row, column = position
        prefix, slot, suffix = wider.rows[row].partition("\u3000")
        self.assertEqual((slot, suffix), ("\u3000", "다라"))
        self.assertTrue(prefix.startswith("2 >"))
        self.assertEqual(column, sum(2 if east_asian_width(character) in "WF" else 1 for character in prefix))
        self.assertEqual((editor.text, editor.cursor, editor.line_index()), (source, 5, 1))
