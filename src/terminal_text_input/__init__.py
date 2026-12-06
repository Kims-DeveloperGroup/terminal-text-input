"""Unicode editing and terminal geometry for embeddable text input."""

from .editor import TextInput, TextInputView, TextInputViewport, document_line_count, editor_display_width
from .shell import InputTextUnit, edit_line, input_text_units, project_input_text

__all__ = [
    "InputTextUnit",
    "TextInput",
    "TextInputView",
    "TextInputViewport",
    "document_line_count",
    "edit_line",
    "editor_display_width",
    "input_text_units",
    "project_input_text",
]
