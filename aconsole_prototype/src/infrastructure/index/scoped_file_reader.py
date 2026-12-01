"""Open one source file only inside its bound root and return a byte slice.

I24's application use case validates the lexical path and the declared scope.
This adapter is the scoped file opener: :class:`PathSanitizer` resolves the
candidate against the bound root before the first read, so a symlink whose
target is outside the root is rejected before any source byte is returned.

The requested range is 1-based and inclusive. Selected lines are streamed, so
only a bounded prefix is retained, and the final prefix is cut on a UTF-8
code-point boundary. The returned :class:`CodeSlice` carries the actual last
line that exists in the file and whether the byte cap shortened the range.
"""

from __future__ import annotations

from pathlib import Path
from typing import BinaryIO, final

from application.use_cases.read_scoped_code import CodeSlice
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.path_sanitizer import PathSanitizer

_UTF8_MAX_BYTES = 4
_READ_CHUNK = 8192


@final
class ScopedFileReader:
    """A root-bound reader that re-checks the actual file location."""

    def __init__(self, root: object) -> None:
        if not isinstance(root, str) or not root.strip() or "\x00" in root:
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message="reader root must be a non-empty path",
                details={"check": "root"},
            )
        self._root: str = root

    @property
    def root(self) -> str:
        """The worktree root this reader refuses to leave."""
        return self._root

    def read_lines(
        self,
        canonical_path: str,
        first_line: int,
        last_line: int,
        byte_cap: int,
    ) -> CodeSlice:
        """Return lines ``first_line..last_line`` inside the bound root."""
        first, last, cap = _validate_request(first_line, last_line, byte_cap)
        relative = PathSanitizer.within_root(self._root, canonical_path)
        root = Path(self._root).resolve()
        full = root / relative
        if not full.resolve().is_relative_to(root):
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.SECURITY,
                message=f"Path '{canonical_path}' escapes root '{self._root}'",
                details={"check": "scope"},
            )
        with full.open("rb") as handle:
            data, last_included, truncated = _read_range(
                handle,
                first,
                last,
                cap,
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise AconsoleError(
                code=ErrorCode.CODEGRAPH_PARSE_ERROR,
                category=ErrorCategory.INFRA,
                message="Code slice is not valid UTF-8 text",
                hint="Read a UTF-8 source file",
                details={"kind": "code_slice_encoding_error", "path": relative},
            ) from error
        return CodeSlice(
            path=relative,
            first_line=first_line,
            last_line=last_included,
            text=text,
            byte_count=len(data),
            truncated=truncated,
        )


def _validate_request(
    first_line: object,
    last_line: object,
    byte_cap: object,
) -> tuple[int, int, int]:
    first = _positive_int(first_line, field="first_line")
    last = _positive_int(last_line, field="last_line")
    cap = _positive_int(byte_cap, field="byte_cap")
    if last < first:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="last_line must be greater than or equal to first_line",
            details={"check": "last_line"},
        )
    return first, last, cap


def _positive_int(value: object, *, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"{field} must be a positive integer",
            details={"check": field},
        )
    return value


def _read_range(
    handle: BinaryIO,
    first_line: int,
    last_line: int,
    byte_cap: int,
) -> tuple[bytes, int, bool]:
    """Stream the selected lines, retaining at most ``byte_cap + 3`` bytes.

    Chunks are scanned for line boundaries so a very long skipped line never
    forces the whole line into memory. Only the selected prefix is retained.
    """
    limit = byte_cap + _UTF8_MAX_BYTES - 1
    data = bytearray()
    line_number = 1
    last_included = first_line - 1
    truncated = False
    stop = False
    while not stop:
        chunk = handle.read(_READ_CHUNK)
        if not chunk:
            break
        start = 0
        while start < len(chunk):
            newline = chunk.find(b"\n", start)
            if newline == -1:
                segment = chunk[start:]
                next_start = len(chunk)
            else:
                segment = chunk[start : newline + 1]
                next_start = newline + 1
            if first_line <= line_number <= last_line:
                last_included = line_number
                room = limit - len(data)
                if room <= 0:
                    truncated = True
                    stop = True
                    break
                if len(segment) > room:
                    data.extend(segment[:room])
                    truncated = True
                    stop = True
                    break
                data.extend(segment)
            if newline == -1:
                start = next_start
                continue
            line_number += 1
            start = next_start
            if line_number > last_line:
                stop = True
                break
    if len(data) > byte_cap:
        data = bytearray(_truncate_utf8(bytes(data), byte_cap))
        truncated = True
    return bytes(data), last_included, truncated


def _truncate_utf8(data: bytes, cap: int) -> bytes:
    """Cut ``data`` to ``cap`` bytes without leaving a partial code point."""
    if len(data) <= cap:
        return data
    end = cap
    while end > 0 and (data[end] & 0xC0) == 0x80:
        end -= 1
    return data[:end]


__all__ = ["ScopedFileReader"]
