# Terminal Text Input

An Apache-2.0 Python package for terminal text fields. It owns source-coordinate
editing and display geometry. Embedders supply keys, present rows and execute
their own submission actions.

```python
from terminal_text_input import TextInput

field = TextInput("가나다라", multiline=False)
field.move("right")
field.move("right")
view = field.render(30, 1, native_caret=True)
field.replace_selection("마")
assert field.text == "가나마다라"
```

`TextInput` preserves literal source, including original line endings. The rows
use cell coordinates and may include display-only spacing for one composing
Hangul syllable. Display rows are suitable for rendering. Access `field.text`
to submit the source.

Use `joined_emoji=True` for a terminal that displays a joined emoji sequence
as a single glyph. Give the same setting to `editor_display_width` when
measuring those rows. Cursor placement is an independent option.

For terminal hosts that may reject a proposed frame, capture
`field.viewport_state()` before rendering. Use `field.restore_viewport(state)`
to restore the accepted scroll position. Source text and selection stay with
the field.

`edit_line`, `input_text_units` and `project_input_text` provide the Story
shell's existing single-line behavior for callers that store immutable input
state. This includes its control escaping and cursor alignment.

Install with Python 3.11 or newer. Run tests with
`uv run --locked python -m unittest discover -s tests`.
