from __future__ import annotations

import math
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]


_DIGITS = frozenset("0123456789")


class JsonTextParser:
    """JSON decoder that returns a concrete value instead of an untyped object."""

    def __init__(self, text: str) -> None:
        self._text: str = text
        self._index: int = 0

    def parse(self) -> JsonValue:
        value = self._value()
        self._skip()
        if self._index != len(self._text):
            _bad("trailing data")
        return value

    def _value(self) -> JsonValue:
        self._skip()
        if self._index >= len(self._text):
            _bad("empty json")
        char = self._text[self._index]
        if char == "n":
            self._literal("null")
            return None
        if char == "t":
            self._literal("true")
            return True
        if char == "f":
            self._literal("false")
            return False
        if char == '"':
            return self._string()
        if char == "[":
            return self._array()
        if char == "{":
            return self._object()
        if char == "-" or char in _DIGITS:
            return self._number()
        _bad("invalid json")

    def _array(self) -> list[JsonValue]:
        self._index += 1
        items: list[JsonValue] = []
        self._skip()
        if self._peek() == "]":
            self._index += 1
            return items
        while True:
            items.append(self._value())
            self._skip()
            if self._peek() == "]":
                self._index += 1
                return items
            self._expect(",")

    def _object(self) -> dict[str, JsonValue]:
        self._index += 1
        parsed: dict[str, JsonValue] = {}
        self._skip()
        if self._peek() == "}":
            self._index += 1
            return parsed
        while True:
            self._skip()
            key = self._string()
            self._skip()
            self._expect(":")
            parsed[key] = self._value()
            self._skip()
            if self._peek() == "}":
                self._index += 1
                return parsed
            self._expect(",")

    def _string(self) -> str:
        self._expect('"')
        chars: list[str] = []
        while self._index < len(self._text):
            char = self._text[self._index]
            self._index += 1
            if char == '"':
                return "".join(chars)
            if char == "\\":
                chars.append(self._escape())
                continue
            if ord(char) < 0x20:
                _bad("raw control character in string")
            chars.append(char)
        _bad("unterminated string")

    def _escape(self) -> str:
        if self._index >= len(self._text):
            _bad("bad escape")
        char = self._text[self._index]
        self._index += 1
        mapping = {
            '"': '"',
            "\\": "\\",
            "/": "/",
            "b": "\b",
            "f": "\f",
            "n": "\n",
            "r": "\r",
            "t": "\t",
        }
        if char in mapping:
            return mapping[char]
        if char == "u":
            hex_digits = self._text[self._index : self._index + 4]
            bad_hex = len(hex_digits) != 4
            bad_hex = bad_hex or any(digit not in "0123456789abcdefABCDEF" for digit in hex_digits)
            if bad_hex:
                _bad("bad unicode escape")
            self._index += 4
            return chr(int(hex_digits, 16))
        _bad("bad escape")

    def _number(self) -> int | float:
        start = self._index
        if self._peek() == "-":
            self._index += 1
        self._digits(integer=True)
        is_float = False
        if self._peek() == ".":
            is_float = True
            self._index += 1
            self._digits()
        if self._peek() in ("e", "E"):
            is_float = True
            self._index += 1
            if self._peek() in ("+", "-"):
                self._index += 1
            self._digits()
        token = self._text[start : self._index]
        if is_float:
            value = float(token)
            if not math.isfinite(value):
                _bad("non-finite float")
            return value
        return int(token)

    def _digits(self, *, integer: bool = False) -> None:
        """ASCII digits; only the integer part forbids a leading zero (``0.05`` is valid)."""
        if self._peek() not in _DIGITS:
            _bad("invalid number")
        if integer and self._text[self._index] == "0":
            self._index += 1
            return
        while self._peek() in _DIGITS:
            self._index += 1

    def _literal(self, token: str) -> None:
        if not self._text.startswith(token, self._index):
            _bad("invalid literal")
        self._index += len(token)

    def _expect(self, token: str) -> None:
        if not self._text.startswith(token, self._index):
            _bad(f"expected {token}")
        self._index += len(token)

    def _peek(self) -> str:
        if self._index >= len(self._text):
            return ""
        return self._text[self._index]

    def _skip(self) -> None:
        while self._index < len(self._text) and self._text[self._index] in " \t\r\n":
            self._index += 1


def _bad(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
    )
