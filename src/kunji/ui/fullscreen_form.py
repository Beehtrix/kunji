"""A full-screen form: every field on one screen, Save and Cancel at the bottom.

Fields come from a list of `Field` definitions, so adding a setting means adding one entry.
The form does not know about config files. It returns the edited values and the caller
decides what to do with them, which lets `kunji keys add` reuse it later.

Keys: ↑/↓ or Tab/Shift+Tab move between fields, Space (or ←/→) changes a toggle or a list,
Enter moves on (or presses a button), Ctrl+S saves, Esc or Ctrl+C cancels.
Colours come from `ui/theme.py` through `palette()`, so the form follows the theme.
"""

from __future__ import annotations

import textwrap
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition, Filter
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import (
    ConditionalContainer,
    Dimension,
    HSplit,
    Layout,
    ScrollablePane,
    VSplit,
    Window,
)
from prompt_toolkit.layout.containers import AnyContainer
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.styles import BaseStyle, Style, merge_styles

from kunji.ui.input import prompt_style
from kunji.ui.theme import palette

Kind = Literal["bool", "choice", "text"]

NARROW_BELOW = 64  # columns; below this the label sits above its value
MIN_COLUMNS = 40  # the form is laid out for 40 columns and up
MIN_ROWS = 12


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: Kind
    help: str = ""
    choices: tuple[str, ...] = ()
    validate: Callable[[str], str | None] | None = None  # text only: error message or None


def form_style() -> BaseStyle:
    p = palette()
    return merge_styles(
        [
            prompt_style(),
            Style.from_dict(
                {
                    "form.title": f"bold {p.accent}",
                    "form.label": "",
                    "form.label.focus": "bold",
                    "form.pointer": f"bold {p.accent}",
                    "form.help": p.dim,
                    "form.keys": p.dim,
                    "form.error": f"bold {p.error}",
                    "form.input": f"bg:{p.muted_bg} {p.muted_fg}",
                    "form.input.focus": f"bg:{p.chip_bg} {p.chip_fg}",
                    "form.on": f"bold {p.accent}",
                    "form.off": p.dim,
                    "form.option": p.dim,
                    "form.option.current": f"bold {p.accent}",
                    "form.focus": f"bg:{p.chip_bg} {p.chip_fg}",
                    "form.button": f"{p.muted_fg} bg:{p.muted_bg}",
                    "form.button.focus": f"bold {p.button_fg} bg:{p.accent}",
                }
            ),
        ]
    )


def terminal_size_ok(columns: int, rows: int) -> bool:
    return columns >= MIN_COLUMNS and rows >= MIN_ROWS


class FormApp:
    """Builds the prompt_toolkit Application for a list of fields."""

    def __init__(
        self,
        fields: Sequence[Field],
        values: dict[str, Any],
        title: str = "Settings",
        save_label: str = "Save",
    ) -> None:
        self.fields = list(fields)
        self.values: dict[str, Any] = dict(values)
        self.title = title
        self.save_label = save_label
        self.buffers: dict[str, Buffer] = {}
        for f in self.fields:
            if f.kind == "text":
                self.buffers[f.key] = Buffer(
                    document=None, multiline=False, name=f.key, accept_handler=None
                )
                self.buffers[f.key].text = str(self.values.get(f.key, ""))
                self.buffers[f.key].cursor_position = len(self.buffers[f.key].text)
        self.windows: list[Window] = []
        self.field_of: dict[Window, Field] = {}
        self.save_win: Window
        self.cancel_win: Window
        self.attempted = False
        self.application: Application[dict[str, Any] | None] = self._build()

    # State -----------------------------------------------------------------------
    def value(self, f: Field) -> Any:
        if f.kind == "text":
            return self.buffers[f.key].text
        return self.values.get(f.key, False if f.kind == "bool" else (f.choices or ("",))[0])

    def error(self, f: Field) -> str | None:
        if f.kind != "text" or f.validate is None:
            return None
        return f.validate(self.buffers[f.key].text)

    def result(self) -> dict[str, Any]:
        return {f.key: self.value(f) for f in self.fields}

    def focused(self) -> Window | None:
        window = get_app().layout.current_window
        return window if window in self.windows else None

    def focused_field(self) -> Field | None:
        window = self.focused()
        return self.field_of.get(window) if window is not None else None

    def _columns(self) -> int:
        return int(get_app().output.get_size().columns)

    def _narrow(self) -> bool:
        return self._columns() < NARROW_BELOW

    def _wrapped(self, text: str, used: int, first: str = "", indent: int = 0) -> str:
        """Word-wrap `text` to the room left after `used` columns; `first` starts line one."""
        width = max(10, self._columns() - used - indent - 1)
        lines = textwrap.wrap(first + text, width, subsequent_indent=" " * len(first)) or [""]
        return "\n".join(" " * indent + line for line in lines)

    def _label_width(self) -> int:
        return max(len(f.label) for f in self.fields) + 5

    # Layout ----------------------------------------------------------------------
    def _build(self) -> Application[dict[str, Any] | None]:
        narrow = Condition(self._narrow)
        wide = ~narrow
        rows: list[AnyContainer] = []
        for f in self.fields:
            rows.append(self._row(f, narrow, wide))

        self.save_win = self._button(self.save_label, self._save)
        self.cancel_win = self._button("Cancel", self._cancel)
        self.windows += [self.save_win, self.cancel_win]

        help_win = Window(
            FormattedTextControl(self._help_text),
            wrap_lines=True,
            height=Dimension(min=1),
            style="class:form.help",
        )
        keys_win = Window(
            FormattedTextControl(self._keys_text),
            wrap_lines=True,
            height=Dimension(min=1),
            style="class:form.keys",
        )
        buttons = VSplit(
            [
                Window(width=1),
                self.save_win,
                Window(width=2),
                self.cancel_win,
                Window(),
            ],
            height=1,
        )
        body = HSplit(
            [
                Window(
                    FormattedTextControl([("class:form.title", f" {self.title}")]),
                    height=1,
                ),
                Window(height=1),
                ScrollablePane(HSplit(rows), show_scrollbar=False),
                help_win,
                keys_win,
                buttons,
            ]
        )
        return Application(
            layout=Layout(body, focused_element=self.windows[0]),
            key_bindings=self._bindings(),
            style=form_style(),
            full_screen=True,
            mouse_support=False,
        )

    def _row(self, f: Field, narrow: Filter, wide: Filter) -> AnyContainer:
        if f.kind == "text":
            value_win = Window(
                BufferControl(buffer=self.buffers[f.key]),
                height=1,
                wrap_lines=False,
                style=lambda f=f: self._input_style(f),  # type: ignore[misc]
            )
        else:
            value_win = Window(
                FormattedTextControl(lambda f=f: self._value_fragments(f), focusable=True),  # type: ignore[misc]
                wrap_lines=True,
                height=Dimension(min=1),
            )
        self.windows.append(value_win)
        self.field_of[value_win] = f

        def label(f: Field = f) -> StyleAndTextTuples:
            on = self.focused() is not None and self.field_of.get(self.focused()) is f  # type: ignore[arg-type]
            return [
                ("class:form.pointer", " ❯ " if on else "   "),
                ("class:form.label.focus" if on else "class:form.label", f.label),
            ]

        def indent_width() -> Dimension:
            return Dimension.exact(self._label_width())

        def error_fragments(f: Field = f) -> StyleAndTextTuples:
            used = 4 if self._narrow() else self._label_width()
            return [("class:form.error", self._wrapped(self.error(f) or "", used, "! "))]

        has_error = Condition(lambda f=f: self.error(f) is not None)  # type: ignore[misc]
        label_line = ConditionalContainer(Window(FormattedTextControl(label), height=1), narrow)
        label_col = ConditionalContainer(
            Window(FormattedTextControl(label), width=indent_width, height=1), wide
        )
        spacer_narrow = ConditionalContainer(Window(width=4, height=1), narrow)
        error_spacer_narrow = ConditionalContainer(Window(width=4, height=1), narrow)
        error_wide = ConditionalContainer(Window(width=indent_width, height=1), wide)
        error_row = ConditionalContainer(
            VSplit(
                [
                    error_wide,
                    error_spacer_narrow,
                    Window(FormattedTextControl(error_fragments), wrap_lines=True),
                ]
            ),
            has_error,
        )
        return HSplit(
            [
                label_line,
                VSplit([label_col, spacer_narrow, value_win, Window(width=1, height=1)]),
                error_row,
                Window(height=1),
            ]
        )

    def _input_style(self, f: Field) -> str:
        return "class:form.input.focus" if self.focused_field() is f else "class:form.input"

    def _value_fragments(self, f: Field) -> StyleAndTextTuples:
        current = self.value(f)
        if f.kind == "bool":
            return [("class:form.on", "[x] on")] if current else [("class:form.off", "[ ] off")]
        out: StyleAndTextTuples = []
        for i, option in enumerate(f.choices):
            if i:
                out.append(("", "  "))
            is_current = option == current
            out.append(
                (
                    "class:form.option.current" if is_current else "class:form.option",
                    f"({'*' if is_current else ' '}) {option}",
                )
            )
        return out

    def _button(self, label: str, handler: Callable[[], None]) -> Window:
        win: Window

        def fragments() -> StyleAndTextTuples:
            style = "class:form.button.focus" if self.focused() is win else "class:form.button"
            return [(style, f" {label} ")]

        kb = KeyBindings()

        @kb.add("enter")
        @kb.add("space")
        def _press(event: KeyPressEvent) -> None:
            handler()

        win = Window(
            FormattedTextControl(fragments, focusable=True, key_bindings=kb),
            width=len(label) + 2,
            height=1,
        )
        return win

    def _help_text(self) -> StyleAndTextTuples:
        f = self.focused_field()
        if f is None:
            return [("", "")]
        if self.attempted and any(self.error(x) for x in self.fields):
            return [("class:form.error", " Fix the fields marked with ! to save.")]
        return [("", self._wrapped(f.help, 0, indent=1))]

    def _keys_text(self) -> StyleAndTextTuples:
        text = "↑/↓ move · space change · enter next · ctrl+s save · esc cancel"
        return [("", self._wrapped(text, 0, indent=1))]

    # Actions ---------------------------------------------------------------------
    def _move(self, step: int) -> None:
        layout = get_app().layout
        window = layout.current_window
        index = self.windows.index(window) if window in self.windows else 0
        layout.focus(self.windows[(index + step) % len(self.windows)])

    def _change(self, direction: int) -> None:
        f = self.focused_field()
        if f is None:
            return
        if f.kind == "bool":
            self.values[f.key] = direction > 0 if direction else not self.value(f)
        elif f.kind == "choice" and f.choices:
            current = self.value(f)
            i = f.choices.index(current) if current in f.choices else -1
            if direction == 0:
                direction = 1
            self.values[f.key] = f.choices[(i + direction) % len(f.choices)]

    def _save(self) -> None:
        self.attempted = True
        for f in self.fields:
            if self.error(f) is not None:
                for window, field in self.field_of.items():
                    if field is f:
                        get_app().layout.focus(window)
                return
        get_app().exit(result=self.result())

    def _cancel(self) -> None:
        get_app().exit(result=None)

    def _bindings(self) -> KeyBindings:
        kb = KeyBindings()
        on_field = Condition(lambda: self.focused_field() is not None)
        on_toggle = Condition(
            lambda: (f := self.focused_field()) is not None and f.kind in ("bool", "choice")
        )
        on_button = Condition(lambda: self.focused() in (self.save_win, self.cancel_win))

        @kb.add("down", eager=True)
        @kb.add("tab", eager=True)
        def _next(event: KeyPressEvent) -> None:
            self._move(1)

        @kb.add("up", eager=True)
        @kb.add("s-tab", eager=True)
        def _prev(event: KeyPressEvent) -> None:
            self._move(-1)

        @kb.add("enter", filter=on_field)
        def _enter(event: KeyPressEvent) -> None:
            self._move(1)

        @kb.add("space", filter=on_toggle)
        def _space(event: KeyPressEvent) -> None:
            self._change(0)

        @kb.add("right", filter=on_toggle)
        def _right(event: KeyPressEvent) -> None:
            self._change(1)

        @kb.add("left", filter=on_toggle)
        def _left(event: KeyPressEvent) -> None:
            self._change(-1)

        @kb.add("right", filter=on_button)
        def _button_right(event: KeyPressEvent) -> None:
            event.app.layout.focus(self.cancel_win)

        @kb.add("left", filter=on_button)
        def _button_left(event: KeyPressEvent) -> None:
            event.app.layout.focus(self.save_win)

        @kb.add("c-s", eager=True)
        def _ctrl_s(event: KeyPressEvent) -> None:
            self._save()

        @kb.add("escape", eager=True)
        @kb.add("c-c", eager=True)
        def _esc(event: KeyPressEvent) -> None:
            self._cancel()

        return kb


def run_form(
    fields: Sequence[Field],
    values: dict[str, Any],
    title: str = "Settings",
    save_label: str = "Save",
) -> dict[str, Any] | None:
    """Show the form. Returns the edited values, or None if the user cancelled."""
    return FormApp(fields, values, title, save_label).application.run()
