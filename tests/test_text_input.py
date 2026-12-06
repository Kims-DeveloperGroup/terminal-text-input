import unittest
from unicodedata import east_asian_width
from unittest.mock import Mock, patch

from terminal_text_input import (
    TextInput,
    document_line_count,
    edit_line,
    editor_display_width,
    input_text_units,
    project_input_text,
)
from terminal_text_input import editor as editor_module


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

    def test_visible_replacements_and_unpaired_modifiers_occupy_separate_cells(self) -> None:
        source = "가\u200c"
        editor = TextInput(source)
        narrow = editor.render(4, 1, native_caret=True)
        self.assertEqual((narrow.rows, narrow.cursor), (("\u3000",), (0, 0)))
        wider = editor.render(5, 1, native_caret=True)
        self.assertEqual((wider.rows, wider.cursor), (("\u3000가�",), (0, 0)))
        self.assertEqual(editor_display_width(wider.rows[0]), 5)
        editor.move("right")
        end = editor.render(5, 1, native_caret=True)
        self.assertEqual((end.rows, end.cursor), (("가�",), (0, 3)))
        self.assertEqual((editor.text, editor.cursor), (source, 2))

        # Replacement separates the emoji from the following control's display glyph.
        emoji = TextInput("👍🏽\u200c", 3).render(5, 1, native_caret=True)
        self.assertEqual((emoji.rows, emoji.cursor), (("👍🏽�",), (0, 3)))
        self.assertEqual(editor_display_width("가🏽"), 4)
        self.assertEqual(editor_display_width("ᄀ난"), 2)

    def test_enter_adds_a_line_break_next_to_mixed_line_endings(self) -> None:
        at_end = TextInput("a\nb\r", 4)
        at_end.newline()
        self.assertEqual((at_end.text, at_end.cursor), ("a\nb\r\r\n", 6))

        before_selection = TextInput("a\rb\nc", 1)
        before_selection.anchor = 3
        before_selection.newline()
        self.assertEqual((before_selection.text, before_selection.cursor), ("a\r\n\nc", 3))

        with_inserted_text = TextInput("a\n", 0)
        with_inserted_text.newline("b\r")
        self.assertEqual((with_inserted_text.text, with_inserted_text.cursor), ("b\r\r\na\n", 4))

    def test_tall_view_reuses_every_visible_line_projection(self) -> None:
        editor = TextInput("\n".join(f"{row}가" for row in range(80)))
        with patch.object(editor_module, "_LineProjection", wraps=editor_module._LineProjection) as projection:
            editor.render(20, 80)
            self.assertEqual(projection.call_count, 80)
            editor.move("right")
            editor.render(20, 80)
            self.assertEqual(projection.call_count, 80)

    def test_joined_emoji_is_a_display_option_independent_of_the_hardware_caret(self) -> None:
        emoji = "👩\u200d🚀"
        editor = TextInput(emoji, len(emoji))
        self.assertEqual(editor_display_width(emoji), 4)
        self.assertEqual(editor_display_width(emoji, joined_emoji=True), 2)
        self.assertEqual(editor.render(10, 1, native_caret=True).cursor, (0, 4))
        self.assertEqual(editor.render(10, 1, native_caret=True, joined_emoji=True).cursor, (0, 2))
        self.assertEqual(editor.render(3, 1, joined_emoji=True).rows, (emoji + "▏",))

    def test_setting_cursor_resets_preferred_column_for_vertical_movement(self) -> None:
        editor = TextInput("abcd\nx\nuvwx", 4)
        editor.move("down")
        self.assertEqual(editor.cursor, 6)
        editor.move("down")
        self.assertEqual(editor.cursor, 11)

        editor.cursor = 1
        editor.move("down")
        editor.move("down")
        self.assertEqual(editor.cursor, 8)

    def test_first_view_of_five_mebibyte_line_has_bounded_grapheme_work(self) -> None:
        visible_source = "한e\u0301👩\u200d🚀끝abcdefghij"
        source = visible_source + "x" * (5 * 1024 * 1024 - len(visible_source.encode("utf-8")))
        editor = TextInput(source, multiline=False)
        grapheme_pattern = editor_module._GRAPHEME
        examined = 0

        def count(match):
            nonlocal examined
            if match is not None:
                examined += 1
                self.assertLessEqual(examined, 4096, "early editing scanned beyond the viewport")
            return match

        def finditer(*args, **kwargs):
            for match in grapheme_pattern.finditer(*args, **kwargs):
                yield count(match)

        instrumented = Mock(wraps=grapheme_pattern)
        instrumented.finditer.side_effect = finditer
        instrumented.match.side_effect = lambda *args, **kwargs: count(grapheme_pattern.match(*args, **kwargs))
        with patch.object(editor_module, "_GRAPHEME", instrumented):
            frame = editor.render(19, 1, native_caret=True, joined_emoji=True)
            editor.move("right")
            after_move = editor.render(19, 1, native_caret=True, joined_emoji=True)

        self.assertGreater(examined, 0)
        self.assertEqual((frame.rows, frame.cursor), (("\u3000한e\u0301👩\u200d🚀끝abcdefghij",), (0, 0)))
        self.assertEqual((after_move.rows, after_move.cursor), (("한\u3000e\u0301👩\u200d🚀끝abcdefghij",), (0, 2)))
        self.assertEqual((editor.text, editor.cursor), (source, 3))

    def test_late_view_preserves_grapheme_boundaries_and_the_next_suffix(self) -> None:
        prefix = "x" * 9000
        cluster_prefix = "한e\u0301👩\u200d🚀"
        source = prefix + cluster_prefix + "다라끝Z"
        editor = TextInput(source)
        editor.render(11, 1, native_caret=True, joined_emoji=True)
        editor.cursor = len(prefix)
        for _ in range(3):
            editor.move("right")
        caret = len(prefix + cluster_prefix)
        self.assertEqual(editor.cursor, caret)
        frame = editor.render(11, 1, native_caret=True, joined_emoji=True)
        self.assertEqual((frame.rows, frame.cursor), (("xx한e\u0301👩\u200d🚀\u3000다",), (0, 7)))

        editor.move("right")
        self.assertEqual(editor.cursor, caret + 2)
        editor.delete(backwards=True)
        self.assertEqual((editor.text, editor.cursor), (prefix + cluster_prefix + "라끝Z", caret))
        updated = editor.render(11, 1, native_caret=True, joined_emoji=True)
        self.assertEqual((updated.rows, updated.cursor), (("xx한e\u0301👩\u200d🚀\u3000라",), (0, 7)))

    def test_early_selection_keeps_bounded_projection_and_exact_markers(self) -> None:
        editor = TextInput("한가나다" + "x" * 9000)
        editor.move("right", selecting=True)
        with patch.object(editor_module, "_LineProjection", wraps=editor_module._LineProjection) as projection:
            frame = editor.render(9, 1, native_caret=True)
            self.assertEqual((frame.rows, frame.cursor), (("⟦한⟧\u3000가",), (0, 4)))
            self.assertEqual(editor.selection, (0, 3))
            editor.cursor = 0
            editor.anchor = 200
            frame = editor.render(9, 1, native_caret=True)
            self.assertEqual((frame.rows, frame.cursor), (("⟦\u3000한가나",), (0, 1)))
            self.assertEqual(editor.selection, (0, 200))
            projection.assert_not_called()

    def test_large_complete_grapheme_does_not_force_projection_of_its_full_suffix(self) -> None:
        grapheme = "e" + "\u0301" * 5000
        editor = TextInput(grapheme + "abcdef" + "x" * 9000)
        with patch.object(editor_module, "_LineProjection", wraps=editor_module._LineProjection) as projection:
            frame = editor.render(8, 1, native_caret=True)
            self.assertEqual((frame.rows, frame.cursor), (("\u3000" + grapheme + "abcde",), (0, 0)))
            projection.assert_not_called()

    def test_shrinking_tall_view_keeps_the_focused_long_line_cached(self) -> None:
        long_line = "가나" * 4000
        editor = TextInput(long_line + "\n" + "\n".join(str(row) for row in range(79)), len(long_line))
        with patch.object(editor_module, "_LineProjection", wraps=editor_module._LineProjection) as projection:
            tall = editor.render(20, 80, native_caret=True)
            self.assertEqual(projection.call_count, 80)
            short = editor.render(20, 1, native_caret=True)
            self.assertEqual(projection.call_count, 80)
            self.assertEqual((short.rows, short.cursor), (tall.rows[:1], tall.cursor))

    def test_restore_viewport_discards_scroll_changes_from_a_rejected_render(self) -> None:
        from terminal_text_input import TextInputViewport

        source = "윗줄\n" + "x" * 30 + "가나다라\n아랫줄"
        offset = len("윗줄\n" + "x" * 30 + "가나")
        editor = TextInput(source, offset)
        reference = TextInput(source, offset)
        for field in (editor, reference):
            field.render(20, 3, native_caret=True, line_numbers=True)
        viewport = editor.viewport_state()
        self.assertIsInstance(viewport, TextInputViewport)

        editor.render(8, 1, native_caret=True, line_numbers=True)
        self.assertNotEqual(editor.viewport_state(), viewport)
        editor.restore_viewport(viewport)
        self.assertEqual(editor.viewport_state(), viewport)

        accepted = editor.render(24, 3, native_caret=True, line_numbers=True)
        expected = reference.render(24, 3, native_caret=True, line_numbers=True)
        self.assertEqual(accepted, expected)
        self.assertEqual(editor.viewport_state(), reference.viewport_state())
        self.assertEqual((editor.text, editor.cursor, editor.selection), (source, offset, None))
