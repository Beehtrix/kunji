"""`kunji ask --json-schema` / `--json`: JSON answers that are checked before they are printed."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jsonschema

from kunji.i18n import t
from kunji.providers import Message
from kunji.providers.base import StructuredOutput

JSON_RULE = "Reply with a single JSON object only: no prose, no code fences."
EXIT_INVALID = 4


class SchemaError(Exception):
    """The schema file cannot be used."""


class InvalidAnswer(Exception):
    """The model's answer is still not valid after one retry."""


def load_schema(path: str) -> dict[str, Any]:
    try:
        text = Path(path).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SchemaError(t("ask.json.schema_unreadable", path=path, error=exc)) from exc
    try:
        schema = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaError(t("ask.json.schema_not_json", path=path, error=exc)) from exc
    if not isinstance(schema, dict):
        raise SchemaError(t("ask.json.schema_not_object", path=path))
    try:
        jsonschema.validators.validator_for(schema).check_schema(schema)
    except jsonschema.SchemaError as exc:
        raise SchemaError(t("ask.json.schema_invalid", path=path, error=exc.message)) from exc
    return schema


def _unfence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.removesuffix("```").strip()
    return text


def check_answer(text: str, schema: dict[str, Any] | None) -> tuple[Any, str]:
    """(parsed JSON, "") when the answer is valid, else (None, what is wrong with it)."""
    try:
        value = json.loads(_unfence(text))
    except json.JSONDecodeError as exc:
        return None, f"The answer is not valid JSON: {exc}"
    if schema is None:
        if not isinstance(value, dict):
            return None, "The answer must be a JSON object."
        return value, ""
    validator = jsonschema.validators.validator_for(schema)(schema)
    errors = sorted(validator.iter_errors(value), key=lambda e: list(map(str, e.absolute_path)))
    if errors:
        where = "/".join(str(p) for p in errors[0].absolute_path) or "(top level)"
        return None, f"The answer does not match the schema at {where}: {errors[0].message}"
    return value, ""


def ask_structured(
    run: Callable[[list[Message], StructuredOutput], str],
    content: Message,
    schema: dict[str, Any] | None,
) -> Any:
    """Ask once; if the answer is invalid, tell the model what is wrong and ask once more."""
    wanted = StructuredOutput(schema)
    messages = [content]
    text = run(messages, wanted)
    value, problem = check_answer(text, schema)
    if not problem:
        return value
    messages = [
        *messages,
        Message("assistant", text),
        Message("user", f"{problem}\nReply again with only the corrected JSON."),
    ]
    text = run(messages, wanted)
    value, problem = check_answer(text, schema)
    if problem:
        raise InvalidAnswer(problem)
    return value
